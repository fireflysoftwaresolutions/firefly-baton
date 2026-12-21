"""``/v1/journal`` over HTTP: each of the six operations answers in the contract's shape, the scopes of its
``x-baton-authorization`` are enforced, another member's history needs the role and the reason (D51), ``as_of`` is
refused while the journal cannot answer it, and the export streams NDJSON lines an auditor can re-hash."""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from pyfly.testing import PyFlyTestClient

from baton_protocol.canonical import canonical_json, entry_hash
from baton_protocol.ids import encode
from baton_server.journal.adapters.web.controller import JournalController
from baton_server.journal.application.bodies import JournalBodies
from baton_server.journal.application.handlers import (
    ExportJournalHandler,
    GetJournalEntryHandler,
    ListChainsHandler,
    ListCheckpointsHandler,
    ListJournalEntriesHandler,
    VerifyJournalHandler,
)
from baton_server.journal.application.ports import TextStore
from baton_server.journal.application.services import JournalService
from baton_server.journal.domain.verification import CheckpointReason
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.references import References
from packages.server.tests.unit.journal.test_journal import ANA, ORG, PROJECT, Harness
from packages.server.tests.unit.journal.test_journal_access import BEN, IDA, team
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

BEANS = (
    JournalController,
    JournalBodies,
    ListJournalEntriesHandler,
    GetJournalEntryHandler,
    ListChainsHandler,
    ListCheckpointsHandler,
    VerifyJournalHandler,
    ExportJournalHandler,
)
REASON = "Investigating%20the%20refund%20incident%20of%20December"


def caller(member: uuid.UUID, role: OrgRole, *scopes: Scope) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(scopes),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member,
        org_role=role,
        token_id=member,
    )


CALLERS = {
    "ana": caller(ANA, OrgRole.MEMBER, Scope.READ, Scope.JOURNAL_READ),
    "ida": caller(IDA, OrgRole.AUDITOR, Scope.READ, Scope.JOURNAL_READ, Scope.JOURNAL_EXPORT),
    "reader": caller(ANA, OrgRole.MEMBER, Scope.READ),
}


@dataclass
class Web:
    client: PyFlyTestClient
    harness: Harness


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    harness = Harness()
    await team(harness)
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (IDA, "Ida")):
        references.person(member, name)
    overrides = {JournalService: harness.service, References: references, TextStore: harness.memory}
    async with web_client(*BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, harness)


def test_entries_answer_in_the_contracts_shape_with_framed_texts(web: Web) -> None:
    page = answer(web.client.get("/v1/journal/entries", headers=bearer("ana")), "listJournalEntries", 200)
    assert sorted(item["payload"]["fencing_token"] for item in page["items"]) == [1, 2]
    first = next(item for item in page["items"] if item["payload"]["fencing_token"] == 1)
    assert first["attribution"]["member"]["display_name"] == "Ana"
    assert first["texts"][0]["text"]["text"] == "reason 1"
    assert first["texts"][0]["erased"] is False
    read = answer(web.client.get(f"/v1/journal/entries/{first['id']}", headers=bearer("ana")), "getJournalEntry", 200)
    assert read == first


def test_another_members_history_is_refused_to_a_member(web: Web) -> None:
    refused = web.client.get(
        f"/v1/journal/entries?member={encode('mbr', BEN)}", headers=bearer("ana", **{"X-Baton-Access-Reason": REASON})
    )
    assert answer(refused, "listJournalEntries", 403)["type"].endswith("/forbidden")


def test_an_auditor_without_a_reason_answers_reason_required_and_with_one_reads(web: Web) -> None:
    path = f"/v1/journal/entries?member={encode('mbr', BEN)}"
    refused = web.client.get(path, headers=bearer("ida"))
    assert answer(refused, "listJournalEntries", 422)["type"].endswith("/reason-required")
    page = answer(
        web.client.get(path, headers=bearer("ida", **{"X-Baton-Access-Reason": REASON})), "listJournalEntries", 200
    )
    assert sorted(item["payload"]["fencing_token"] for item in page["items"]) == [2, 3, 4]
    assert [(reader, subject) for reader, subject, _, _ in web.harness.subjects.permitted] == [(IDA, BEN)]


def test_the_journal_read_scope_is_required(web: Web) -> None:
    refused = web.client.get("/v1/journal/entries", headers=bearer("reader"))
    assert answer(refused, "listJournalEntries", 403)["type"].endswith("/insufficient-scope")


def test_as_of_is_refused_rather_than_answered_with_the_current_journal(web: Web) -> None:
    refused = web.client.get("/v1/journal/chains?as_of=12", headers=bearer("ana"))
    assert answer(refused, "listChains", 422)["errors"][0]["pointer"] == "/query/as_of"


async def test_chains_and_their_checkpoints_answer_in_the_contracts_shape(web: Web) -> None:
    chain_id = await web.harness.project_chain()
    await web.harness.writer.write(web.harness.memory.summary(chain_id), CheckpointReason.HOURLY, ORG)
    chains = answer(web.client.get("/v1/journal/chains", headers=bearer("ana")), "listChains", 200)
    assert {item["kind"] for item in chains["items"]} == {"organization", "project"}
    project = next(item for item in chains["items"] if item["kind"] == "project")
    assert project["project"] == encode("prj", PROJECT)
    assert project["latest_checkpoint"]["reason"] == "hourly"
    checkpoints = answer(
        web.client.get(f"/v1/journal/chains/{project['id']}/checkpoints", headers=bearer("ana")), "listCheckpoints", 200
    )
    assert [item["body"]["last_seq"] for item in checkpoints["items"]] == [project["head_seq"]]


def test_a_verification_by_project_answers_the_chains_result(web: Web) -> None:
    verified = answer(
        web.client.post("/v1/journal/verifications", headers=bearer("ana"), json={"project": encode("prj", PROJECT)}),
        "verifyJournal",
        200,
    )
    assert (verified["verified"], verified["entries"], verified["first_seq"]) == (True, 2, 1)


def test_a_verification_refuses_unknown_fields(web: Web) -> None:
    refused = web.client.post("/v1/journal/verifications", headers=bearer("ana"), json={"chain_kind": "project"})
    answer(refused, "verifyJournal", 422)


async def test_the_export_is_ndjson_whose_hashes_an_auditor_recomputes(web: Web) -> None:
    chain_id = await web.harness.project_chain()
    response = web.client.get(f"/v1/journal/export?chain={encode('chn', chain_id)}", headers=bearer("ida"))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    lines = [json.loads(line) for line in response.body.decode().splitlines()]
    assert lines[0]["format"] == "baton-journal-export"
    previous = "0" * 64
    for line in (line for line in lines if "entry" in line):
        assert line["prev_hash"] == previous
        assert entry_hash(canonical_json(line["entry"]), previous) == line["hash"]
        previous = line["hash"]
    assert any("checkpoint" in line for line in lines)


async def test_the_export_needs_its_own_scope(web: Web) -> None:
    chain_id = await web.harness.memory.chain_id(ORG, ChainRef.project(PROJECT))
    refused = web.client.get(f"/v1/journal/export?chain={encode('chn', chain_id)}", headers=bearer("ana"))
    assert answer(refused, "exportJournal", 403)["type"].endswith("/insufficient-scope")
