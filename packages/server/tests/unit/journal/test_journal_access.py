"""Who reads which part of the journal: another member's history behind the role and the reason (D51, ADR 0025),
entries and chains of visible projects only, exports of the organization's chain to admins and auditors, texts only
for them, erased texts null, and verification of a chain's prefix."""

import dataclasses
import uuid
from collections.abc import Sequence

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.journal.application.bodies import entry_body
from baton_server.journal.application.ports import EntryQuery, SessionSubject, TextView
from baton_server.journal.domain.access import Reader
from baton_server.journal.domain.entries import ChainHead, Entry, seal
from baton_server.journal.domain.verification import Failure, verify_chain
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.journal.fakes import exported
from packages.server.tests.unit.journal.test_journal import ANA, ORG, PROJECT, Harness
from packages.server.tests.unit.shared.clock import START

BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
IDA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000c0c0")
OTHER_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
BENS_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000ab0b0")
BENS_SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000005b0b0")
REASON = "Investigating%20the%20refund%20incident%20of%20December"
EVERY_PAGE = PageRequest(limit=100)


def caller(member: uuid.UUID, role: OrgRole = OrgRole.MEMBER, *scopes: Scope) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(scopes or (Scope.JOURNAL_READ, Scope.JOURNAL_EXPORT)),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member,
        org_role=role,
    )


async def record(
    harness: Harness,
    member: uuid.UUID,
    project: uuid.UUID | None,
    n: int,
    *,
    session_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
) -> None:
    chain = ChainRef.project(project) if project is not None else ChainRef.organization(ORG)
    who = Attribution(
        org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=member, session_id=session_id, agent_id=agent_id
    )
    text = TextField("reason", f"reason {n}", member)
    event = DomainEvent("claim.granted", "claim", uuid.UUID(int=n), {"mode": "exclusive", "fencing_token": n}, (text,))
    await harness.journal.record(ORG, chain, [event], who, project_id=project)


async def team(harness: Harness) -> None:
    """Ana's entry and Ben's entry (in his session) in the project; Ben's in another project; Ben's in the
    organization chain."""
    await record(harness, ANA, PROJECT, 1)
    await record(harness, BEN, PROJECT, 2, session_id=BENS_SESSION, agent_id=BENS_AGENT)
    await record(harness, BEN, OTHER_PROJECT, 3)
    await record(harness, BEN, None, 4)
    harness.subjects.agents[BENS_AGENT] = BEN
    harness.subjects.sessions[BENS_SESSION] = SessionSubject(BEN, listable=False)


def fencing(entries: Sequence[Entry]) -> list[int]:
    return sorted(int(entry.payload["fencing_token"]) for entry in entries)


async def test_a_member_cannot_filter_by_another_members_history() -> None:
    harness = Harness()
    await team(harness)
    with pytest.raises(Forbidden):
        await harness.service.list_entries(
            caller(ANA), EntryQuery(member_id=BEN), EVERY_PAGE, filters=("member",), reason_header=REASON
        )
    assert harness.subjects.permitted == []


async def test_an_auditor_needs_a_reason_to_read_another_members_history() -> None:
    harness = Harness()
    await team(harness)
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.list_entries(caller(IDA, OrgRole.AUDITOR), EntryQuery(member_id=BEN), EVERY_PAGE)
    assert refused.value.slug == ProblemType.REASON_REQUIRED
    assert harness.subjects.permitted == []


async def test_an_auditors_read_of_another_members_history_is_recorded_before_it_answers() -> None:
    harness = Harness()
    await team(harness)
    found = await harness.service.list_entries(
        caller(IDA, OrgRole.AUDITOR),
        EntryQuery(member_id=BEN),
        EVERY_PAGE,
        filters=("member", "from"),
        reason_header=REASON,
    )
    assert fencing(found.items) == [2, 3, 4]
    assert harness.subjects.permitted == [
        (IDA, BEN, ("from", "member"), "Investigating the refund incident of December")
    ]


async def test_reading_ones_own_history_needs_no_reason() -> None:
    harness = Harness()
    await team(harness)
    found = await harness.service.list_entries(caller(ANA), EntryQuery(member_id=ANA), EVERY_PAGE)
    assert fencing(found.items) == [1]
    assert harness.subjects.permitted == []


async def test_an_agent_filter_names_its_members_history() -> None:
    harness = Harness()
    await team(harness)
    with pytest.raises(Forbidden):
        await harness.service.list_entries(caller(ANA), EntryQuery(agent_id=BENS_AGENT), EVERY_PAGE)


async def test_a_session_the_reader_may_list_anyway_needs_no_reason() -> None:
    harness = Harness()
    await team(harness)
    harness.subjects.sessions[BENS_SESSION] = SessionSubject(BEN, listable=True)
    found = await harness.service.list_entries(caller(ANA), EntryQuery(session_id=BENS_SESSION), EVERY_PAGE)
    assert fencing(found.items) == [2]
    assert harness.subjects.permitted == []


async def test_an_older_session_of_another_member_needs_the_role_and_the_reason() -> None:
    harness = Harness()
    await team(harness)
    with pytest.raises(Forbidden):
        await harness.service.list_entries(caller(ANA), EntryQuery(session_id=BENS_SESSION), EVERY_PAGE)


async def test_an_unfiltered_reader_sees_visible_projects_and_their_own_entries_only() -> None:
    harness = Harness()
    await team(harness)
    found = await harness.service.list_entries(caller(ANA), EntryQuery(), EVERY_PAGE)
    assert fencing(found.items) == [1, 2]  # Ben's other project and Ben's organization entry stay out


async def test_an_admin_reads_the_whole_organization_without_a_filter() -> None:
    harness = Harness()
    await team(harness)
    found = await harness.service.list_entries(caller(IDA, OrgRole.ADMIN), EntryQuery(), EVERY_PAGE)
    assert fencing(found.items) == [1, 2, 3, 4]


async def test_an_entry_of_an_invisible_project_is_not_found() -> None:
    harness = Harness()
    await team(harness)
    hidden = next(entry for entry in await all_entries(harness) if entry.project_id == OTHER_PROJECT)
    with pytest.raises(NotFound):
        await harness.service.get_entry(caller(ANA), hidden.id)
    assert (await harness.service.get_entry(caller(IDA, OrgRole.AUDITOR), hidden.id)).id == hidden.id


async def test_chains_of_invisible_projects_are_left_out() -> None:
    harness = Harness()
    await team(harness)
    chains = await harness.service.list_chains(caller(ANA), EVERY_PAGE)
    assert {chain.ref for chain in chains.items} == {ChainRef.project(PROJECT), ChainRef.organization(ORG)}
    other = await harness.memory.chain_id(ORG, ChainRef.project(OTHER_PROJECT))
    with pytest.raises(NotFound):
        await harness.service.verify(caller(ANA), other)


async def test_the_organizations_chain_is_exported_to_admins_and_auditors_only() -> None:
    harness = Harness()
    await team(harness)
    organization = await harness.memory.chain_id(ORG, ChainRef.organization(ORG))
    with pytest.raises(Forbidden):
        await exported(harness.service, caller(ANA), organization)
    lines = await exported(harness.service, caller(IDA, OrgRole.AUDITOR), organization)
    assert [line["entry"]["payload"]["fencing_token"] for line in lines if "entry" in line] == [4]


async def test_an_export_carries_an_erased_text_as_null_and_keeps_its_commitment() -> None:
    harness = Harness()
    await team(harness)
    await harness.service.erase_member_texts(ORG, BEN)
    chain = await harness.project_chain()
    lines = await exported(harness.service, caller(IDA, OrgRole.AUDITOR), chain)
    entries = [line for line in lines if "entry" in line]
    texts = {line["entry"]["payload"]["fencing_token"]: list(line["texts"].values()) for line in entries}
    assert texts == {1: ["reason 1"], 2: [None]}
    assert all(line["entry"]["texts"][0]["commitment"] for line in entries)
    assert (await harness.service.verify_chain(ORG, chain)).verified


async def test_a_prefix_verifies_up_to_its_last_entry() -> None:
    harness = Harness()
    for n in range(1, 6):
        await record(harness, ANA, PROJECT, n)
    chain = await harness.project_chain()
    entries = harness.memory.entries_by_chain[chain]
    entries[3] = dataclasses.replace(entries[3], payload={"fencing_token": 99})
    prefix = await harness.service.verify(caller(ANA), chain, to_seq=3)
    assert (prefix.verified, prefix.entries, prefix.last_seq) == (True, 3, 3)
    whole = await harness.service.verify(caller(ANA), chain)
    assert (whole.verified, whole.failure, whole.at_seq) == (False, Failure.ALTERED, 4)


async def all_entries(harness: Harness) -> list[Entry]:
    return [entry for entries in harness.memory.entries_by_chain.values() for entry in entries]


async def test_the_verifier_stops_at_the_prefix_even_when_handed_more_entries() -> None:
    harness = Harness()
    for n in range(1, 6):
        await record(harness, ANA, PROJECT, n)
    chain = await harness.project_chain()
    entries = harness.memory.entries_by_chain[chain]
    entries[3] = dataclasses.replace(entries[3], payload={"fencing_token": 99})
    head = harness.memory.heads[chain]
    result = await verify_chain(head, harness.memory.walk(ORG, chain, 1, 5), [], through_seq=3)
    assert (result.verified, result.entries, result.last_seq) == (True, 3, 3)


def test_an_erased_text_is_never_shown_even_if_a_body_was_left_behind() -> None:
    text_id = uuid.uuid4()
    entry = dataclasses.replace(_an_entry(), text_refs=(("reason", text_id, "ab" * 32),), texts=())
    left_behind = TextView(text_id, "reason", "should be gone", BEN, erased=True)
    body = entry_body(entry, _NoBook(), {text_id: left_behind})
    assert body["texts"] == [{"field": "reason", "text": None, "commitment": "ab" * 32, "erased": True}]


def test_an_entrys_subject_answers_as_the_typeid_of_its_type_and_any_other_subject_as_it_is() -> None:
    entry = _an_entry()
    assert entry_body(entry, _NoBook(), {})["subject"] == {"type": "claim", "id": encode("clm", uuid.UUID(int=1))}
    keyed = dataclasses.replace(entry, subject_type="scope", subject_id="src:0193e2a4/payments/**")
    assert entry_body(keyed, _NoBook(), {})["subject"] == {"type": "scope", "id": "src:0193e2a4/payments/**"}


class _NoBook:
    def member(self, member_id: uuid.UUID | None) -> dict[str, object] | None:
        return None

    def agent(self, agent_id: uuid.UUID | None) -> dict[str, object] | None:
        return None

    def attribution(self, attribution: Attribution, at: object) -> dict[str, object]:
        return {}


def _an_entry() -> Entry:
    head = ChainHead(uuid.uuid4(), 0, "0" * 64)
    event = DomainEvent("claim.granted", "claim", uuid.UUID(int=1), {"fencing_token": 1})
    who = Attribution(org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=BEN)
    return seal(
        head=head,
        org_id=ORG,
        entry_id=uuid.uuid4(),
        event=event,
        recorded_at=START,
        project_id=PROJECT,
        attribution=who,
        text_ids=[],
    )


async def test_a_token_limited_to_one_project_reads_that_project_only_even_for_an_admin() -> None:
    harness = Harness()
    await team(harness)
    harness.readers.projects[IDA] = frozenset({PROJECT, OTHER_PROJECT})
    delegated = dataclasses.replace(caller(IDA, OrgRole.ADMIN), project_ids=frozenset({PROJECT}))
    found = await harness.service.list_entries(delegated, EntryQuery(), EVERY_PAGE)
    assert fencing(found.items) == [1, 2]
    organization = await harness.memory.chain_id(ORG, ChainRef.organization(ORG))
    with pytest.raises(Forbidden):
        await exported(harness.service, delegated, organization)


async def test_an_admin_whose_token_is_limited_to_a_project_exports_it_without_its_texts() -> None:
    harness = Harness()
    await team(harness)
    harness.readers.projects[IDA] = frozenset({PROJECT})
    chain = await harness.project_chain()
    whole = await exported(harness.service, caller(IDA, OrgRole.ADMIN), chain)
    assert any("texts" in line for line in whole)
    delegated = dataclasses.replace(caller(IDA, OrgRole.ADMIN), project_ids=frozenset({PROJECT}))
    lines = await exported(harness.service, delegated, chain)
    assert [line["entry"]["payload"]["fencing_token"] for line in lines if "entry" in line] == [1, 2]
    assert all("texts" not in line for line in lines)


def test_a_reader_with_no_member_sees_no_entry_that_has_no_member_either() -> None:
    nobody = Reader.of(None, None, frozenset())
    assert not nobody.sees_entry(project_id=OTHER_PROJECT, member_id=None)
    assert Reader.of(None, None, frozenset({OTHER_PROJECT})).sees_entry(project_id=OTHER_PROJECT, member_id=None)
