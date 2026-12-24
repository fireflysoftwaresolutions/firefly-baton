"""``/v1/journal`` over HTTP: each of the six operations answers in the contract's shape, the scopes of its
``x-baton-authorization`` are enforced, another member's history needs the role and the reason (D51), every read
answers its journal position (``as_of`` the position it resolved, with its commit time), and the export streams
NDJSON lines an auditor can re-hash."""

import datetime as dt
import io
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from pyfly.testing import PyFlyTestClient

from baton_cli.cli import run
from baton_cli.context import CONFLICT, DONE, Context
from baton_protocol.canonical import canonical_json, entry_hash
from baton_protocol.ids import encode
from baton_sdk import BatonClient
from baton_server.journal.adapters.web.controller import JournalController
from baton_server.journal.application.api import Journal
from baton_server.journal.application.bodies import JournalBodies
from baton_server.journal.application.handlers import (
    ExportJournalHandler,
    GetJournalEntryHandler,
    ListChainsHandler,
    ListCheckpointsHandler,
    ListJournalEntriesHandler,
    VerifyJournalHandler,
    VerifyStateHandler,
)
from baton_server.journal.application.ports import AsOf, StateFold, TextStore, VerifiedState
from baton_server.journal.application.services import JournalService
from baton_server.journal.application.state_verification import StateVerifier
from baton_server.journal.domain.state import Folded, Stated
from baton_server.journal.domain.verification import CheckpointReason
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.fakes import MemoryPositions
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
    overrides = {
        JournalService: harness.service,
        References: references,
        TextStore: harness.memory,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions(head=12))),
    }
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


def test_a_path_filter_takes_a_folder_glob_and_refuses_any_other_glob(web: Web) -> None:
    folder = web.client.get("/v1/journal/entries", params={"path": "src/api/**"}, headers=bearer("ana"))
    glob = web.client.get("/v1/journal/entries", params={"path": "src/*.py"}, headers=bearer("ana"))

    answer(folder, "listJournalEntries", 200)
    refused = answer(glob, "listJournalEntries", 422)
    assert refused["type"].endswith("/invalid-path")
    assert refused["errors"] == [{"pointer": "/query/path", "message": "glob"}]


def test_the_journal_read_scope_is_required(web: Web) -> None:
    refused = web.client.get("/v1/journal/entries", headers=bearer("reader"))
    assert answer(refused, "listJournalEntries", 403)["type"].endswith("/insufficient-scope")


def test_a_read_answers_the_head_now_and_the_position_it_resolved_as_of_a_moment(web: Web) -> None:
    now = web.client.get("/v1/journal/chains", headers=bearer("ana"))
    then = web.client.get("/v1/journal/chains?as_of=7", headers=bearer("ana"))
    future = web.client.get("/v1/journal/chains?as_of=13", headers=bearer("ana"))
    answer(now, "listChains", 200)
    answer(then, "listChains", 200)
    assert (now.headers["baton-journal-position"], now.headers.get("baton-as-of")) == ("12", None)
    assert (then.headers["baton-journal-position"], then.headers["baton-as-of"]) == ("7", "2026-12-21T10:07:00.000000Z")
    assert answer(future, "listChains", 422)["slug"] == "as-of-in-future"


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


# verifyState ---------------------------------------------------------------------------------------------------------

CLAIM = "0193e2a4-5b1c-7d2e-8f00-00000000c1a1"
GRANTED = {"state": "granted", "mode": "exclusive", "lease_class": "session", "fencing_token": 4, "version": 2}
RECORDED_AT = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


class Fold(StateFold):
    """The fold of a journal holding one granted claim at position 6."""

    def __init__(self) -> None:
        self.held = False

    async def try_lock(self, org_id: uuid.UUID) -> bool:
        return not self.held

    async def hold_for_walk(self) -> None:
        return None

    async def folded(
        self,
        org_id: uuid.UUID,
        subject_type: str,
        moment: AsOf,
        *,
        project_id: uuid.UUID | None,
        after: str | None,
        limit: int,
    ) -> tuple[Sequence[Folded], str | None]:
        if subject_type != "claim" or after is not None:
            return [], None
        return [Folded(CLAIM, GRANTED, 6, RECORDED_AT)], None

    async def claims_removed_before(self, org_id: uuid.UUID, moment: AsOf) -> dt.datetime | None:
        return None

    async def projects(self, org_id: uuid.UUID, subject_type: str) -> Sequence[uuid.UUID]:
        return [PROJECT] if subject_type == "claim" else []


class States(VerifiedState):
    def __init__(self) -> None:
        self.claim = dict(GRANTED)

    async def stated(
        self,
        org_id: uuid.UUID,
        subject_type: str,
        moment: AsOf,
        *,
        project_id: uuid.UUID | None,
        after: str | None,
        limit: int,
    ) -> Sequence[Stated]:
        if subject_type != "claim" or after is not None:
            return []
        return [Stated(CLAIM, self.claim)]

    async def projects(self, org_id: uuid.UUID, subject_type: str) -> Sequence[uuid.UUID]:
        return [PROJECT] if subject_type == "claim" else []


class Positions:
    async def head(self, org_id: uuid.UUID) -> int:
        return 7

    async def resolve(self, org_id: uuid.UUID, as_of: int | dt.datetime) -> AsOf:
        return AsOf(int(as_of), RECORDED_AT, 7)  # type: ignore[arg-type]


@dataclass
class Verifying:
    client: PyFlyTestClient
    harness: Harness
    fold: Fold
    states: States


@pytest.fixture
async def verifying() -> AsyncIterator[Verifying]:
    harness = Harness()
    harness.readers.projects[IDA] = frozenset({PROJECT})  # an auditor sees every project of the organization
    fold, states = Fold(), States()
    verifier = StateVerifier(fold, states, Positions(), harness.journal, readers=harness.readers)  # type: ignore[arg-type]
    overrides = {
        JournalService: harness.service,
        StateVerifier: verifier,
        References: FakeReferences(),
        TextStore: harness.memory,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions(head=12))),
    }
    async with web_client(*BEANS, VerifyStateHandler, callers=CALLERS, overrides=overrides) as client:
        yield Verifying(client, harness, fold, states)


def state_verified(harness: Harness) -> list[Any]:
    return [
        e for entries in harness.memory.entries_by_chain.values() for e in entries if e.type == "journal.state_verified"
    ]


def test_verify_state_answers_agreement_in_the_contracts_shape_and_journals_it(verifying: Verifying) -> None:
    sent = verifying.client.post("/v1/journal/state-verifications", json={}, headers=bearer("ida"))
    body = answer(sent, "verifyState", 200)

    assert (body["agree"], body["position"], body["difference"]) == (True, 7, None)
    assert body["checked"] == {"claims": 1, "work_items": 0, "handoffs": 0, "runs": 0}
    (entry,) = state_verified(verifying.harness)
    assert body["entry"] == encode("jre", entry.id)
    assert entry.payload["agree"] is True
    assert entry.payload["families"] == ["claims", "work_items", "handoffs", "runs"]


def test_verify_state_answers_the_first_difference_and_journals_its_place_without_values(verifying: Verifying) -> None:
    verifying.states.claim["fencing_token"] = 5
    sent = verifying.client.post(
        "/v1/journal/state-verifications", json={"families": ["claims"], "up_to_position": 7}, headers=bearer("ida")
    )
    body = answer(sent, "verifyState", 200)

    assert body["agree"] is False
    assert body["difference"] == {
        "family": "claims",
        "subject": encode("clm", uuid.UUID(CLAIM)),
        "field": "fencing_token",
        "journal_value": 4,
        "state_value": 5,
        "missing_in": None,
        "journal_position": 6,
    }
    (entry,) = state_verified(verifying.harness)
    assert entry.payload["difference"] == {
        "family": "claims",
        "subject": CLAIM,
        "field": "fencing_token",
        "journal_position": 6,
    }


def test_verify_state_is_for_admins_and_auditors_and_one_at_a_time(verifying: Verifying) -> None:
    member = verifying.client.post("/v1/journal/state-verifications", json={}, headers=bearer("ana"))
    assert answer(member, "verifyState", 403)["type"].endswith("/forbidden")
    verifying.fold.held = True
    running = verifying.client.post("/v1/journal/state-verifications", json={}, headers=bearer("ida"))
    assert answer(running, "verifyState", 409)["type"].endswith("/verification-running")
    assert state_verified(verifying.harness) == []


def test_verify_state_refuses_unknown_and_repeated_families(verifying: Verifying) -> None:
    unknown = verifying.client.post(
        "/v1/journal/state-verifications", json={"families": ["notes"]}, headers=bearer("ida")
    )
    repeated = verifying.client.post(
        "/v1/journal/state-verifications", json={"families": ["claims", "claims"]}, headers=bearer("ida")
    )
    assert unknown.status_code in (400, 422)
    assert repeated.status_code in (400, 422)
    assert state_verified(verifying.harness) == []


def test_a_repeated_verification_inside_the_minute_answers_429_with_retry_after(verifying: Verifying) -> None:
    sent = {"families": ["claims"]}
    first = verifying.client.post("/v1/journal/state-verifications", json=sent, headers=bearer("ida"))
    again = verifying.client.post("/v1/journal/state-verifications", json=sent, headers=bearer("ida"))
    other = verifying.client.post("/v1/journal/state-verifications", json={"families": ["runs"]}, headers=bearer("ida"))

    answer(first, "verifyState", 200)
    assert answer(again, "verifyState", 429)["type"].endswith("/rate-limited")
    assert 1 <= int(again.headers["retry-after"]) <= 60
    answer(other, "verifyState", 200)
    assert len(state_verified(verifying.harness)) == 2


def test_verify_state_of_a_project_nobody_can_see_answers_404(verifying: Verifying) -> None:
    unknown = verifying.client.post(
        "/v1/journal/state-verifications", json={"project": encode("prj", uuid.uuid4())}, headers=bearer("ida")
    )
    known = verifying.client.post(
        "/v1/journal/state-verifications", json={"project": encode("prj", PROJECT)}, headers=bearer("ida")
    )

    assert answer(unknown, "verifyState", 404)["type"].endswith("/not-found")
    answer(known, "verifyState", 200)
    assert len(state_verified(verifying.harness)) == 1


def test_a_retried_verification_replays_its_first_answer(verifying: Verifying) -> None:
    """AC-250 (in part: another body refused, claim command): A retried command answers the first answer."""
    headers = bearer("ida", **{"Idempotency-Key": "nightly-2026-12-22"})
    first = answer(
        verifying.client.post("/v1/journal/state-verifications", json={}, headers=headers), "verifyState", 200
    )
    verifying.states.claim["version"] = 3
    again = verifying.client.post("/v1/journal/state-verifications", json={}, headers=headers)

    assert answer(again, "verifyState", 200) == first
    assert again.headers["idempotency-replayed"] == "true"
    assert len(state_verified(verifying.harness)) == 1


class Forwarded(httpx.BaseTransport):
    """An HTTP transport that sends each request to the test's application through its test client."""

    def __init__(self, client: PyFlyTestClient) -> None:
        self._client = client._client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        sent = self._client.request(
            request.method, str(request.url), headers=dict(request.headers), content=request.read()
        )
        return httpx.Response(sent.status_code, headers=sent.headers, content=sent.content)


@dataclass
class Device(Context):
    """The CLI on a device whose requests reach this test's server."""

    transport: Any = None

    def client(
        self, *, authenticated: bool = True, origin: str | None = None, admin: bool = False, device: bool = False
    ) -> BatonClient:
        return BatonClient("http://testserver", "ida", transport=self.transport)


def test_baton_verify_state_exits_0_on_agreement_and_3_on_a_difference(verifying: Verifying) -> None:
    transport = Forwarded(verifying.client)
    printed = io.StringIO()
    agreed = Device({}, out=printed, err=io.StringIO(), transport=transport)
    assert run(["verify", "state"], agreed) == DONE
    assert "state agrees with the journal up to position 7" in printed.getvalue()

    verifying.states.claim["mode"] = "shared"
    reported = io.StringIO()
    differs = Device({}, out=reported, err=io.StringIO(), transport=transport)
    assert run(["verify", "state", "--families", "claims", "--position", "7"], differs) == CONFLICT == 3
    assert "state DISAGREES with the journal: claims clm_" in reported.getvalue()
    assert "mode (journal position 6)" in reported.getvalue()
