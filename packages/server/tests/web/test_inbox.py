"""``/v1/requests`` and ``/v1/inbox`` over HTTP: the controllers send their commands and queries on pyfly's buses,
every answer validates against contracts/openapi.yaml, idempotency keys replay, and the inbox's rules (who answers,
who sees a request) answer as the contract's problems."""

import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from dataclasses import dataclass

import pytest
from pyfly.testing import PyFlyTestClient
from pyfly.testing.client import TestResponse

from baton_protocol.ids import encode
from baton_server.inbox.adapters.web.controller import InboxController
from baton_server.inbox.application.api import Decider, DeciderBasis, TakeFor
from baton_server.inbox.application.bodies import InboxBodies
from baton_server.inbox.application.handlers import (
    AnswerRequestHandler,
    CreateRequestHandler,
    DeclineRequestHandler,
    GetRequestHandler,
    ListInboxHandler,
    ListRequestsHandler,
    MarkInboxDoneHandler,
    TakeInboxItemHandler,
    WithdrawRequestHandler,
)
from baton_server.inbox.application.ports import Directory as DirectoryPort
from baton_server.inbox.application.ports import (
    PersonLoad,
    RequesterLoads,
    RequestSubject,
    RequestSubjects,
    StepMarks,
    StepRuns,
)
from baton_server.inbox.application.ports import StepLedger as StepLedgerPort
from baton_server.inbox.application.services import InboxService
from baton_server.inbox.application.step_approvals import StepApprovalService
from baton_server.inbox.application.takes import TakeRequests
from baton_server.journal.application.api import Journal
from baton_server.portfolio.application.services import ProjectRegistration
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.kernel.references import References
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.inbox.test_inbox_services import (
    ANA,
    BEN,
    BENS_AGENT,
    CARL,
    ORG,
    TEAM,
    Harness,
    principal,
)
from packages.server.tests.unit.inbox.test_step_approvals import RUN, STEP, SUBJECT, state
from packages.server.tests.unit.work.fakes import MemoryPositions
from packages.server.tests.web.support import FakeReferences, answer, bearer, web_client

SOURCES_STEP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-57e900000016")
"""A second run step waiting for approval: checking the study's sources."""
SOURCES_RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-2a0000000016")

CONTROLLER_BEANS = (
    InboxController,
    InboxBodies,
    CreateRequestHandler,
    AnswerRequestHandler,
    DeclineRequestHandler,
    WithdrawRequestHandler,
    MarkInboxDoneHandler,
    TakeInboxItemHandler,
    GetRequestHandler,
    ListRequestsHandler,
    ListInboxHandler,
)


def caller(
    member: uuid.UUID,
    *,
    scopes: frozenset[Scope] = ALL_SCOPES,
    agent: uuid.UUID | None = None,
    trust: TrustLevel = TrustLevel.DEVICE_CLI,
    console_session: uuid.UUID | None = None,
) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(scopes),
        trust=trust,
        surface=Surface.LOCAL,
        member_id=member,
        org_role=OrgRole.MEMBER,
        agent_id=agent,
        token_id=member,
        console_session_id=console_session,
    )


CALLERS = {
    "ana": caller(ANA, trust=TrustLevel.CONSOLE),
    "ana-console": caller(ANA, trust=TrustLevel.CONSOLE, console_session=uuid.UUID(int=77)),
    "ben": caller(BEN),
    "bens-agent": caller(BEN, agent=BENS_AGENT, trust=TrustLevel.MCP_DEVICE),
    "carl": caller(CARL),
    "reader": caller(BEN, scopes=frozenset({Scope.READ})),
}


class FakeLoads(RequesterLoads):
    """Loads as the work and identity contexts answer them, with whose view each read was computed for."""

    def __init__(self) -> None:
        self.found: dict[uuid.UUID, PersonLoad] = {}
        self.readers: list[uuid.UUID | None] = []

    async def loads(self, reader: Principal, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonLoad]:
        self.readers.append(reader.member_id)
        return {member: self.found[member] for member in member_ids if member in self.found}


class FakeStepMarks(StepMarks):
    """The ledger's marks of run steps, with each batch the inbox asked for."""

    def __init__(self) -> None:
        self.found: dict[uuid.UUID, list[dict[str, object]]] = {}
        self.asked: list[dict[uuid.UUID, uuid.UUID | None]] = []

    async def steps_marks(
        self, org_id: uuid.UUID, steps: Mapping[uuid.UUID, uuid.UUID | None]
    ) -> Mapping[uuid.UUID, list[dict[str, object]]]:
        self.asked.append(dict(steps))
        return {step: self.found.get(step, []) for step in steps}


class FakeStepRuns(StepRuns):
    """The execution context's run of each step, with each batch the inbox asked for."""

    def __init__(self) -> None:
        self.found: dict[uuid.UUID, uuid.UUID] = {}
        self.asked: list[set[uuid.UUID]] = []

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        self.asked.append(set(step_ids))
        return {step: self.found[step] for step in step_ids if step in self.found}


class HarnessSubjects(RequestSubjects):
    """The subjects of the harness's stored requests, as the SQL repository reads them in one query."""

    def __init__(self, harness: Harness) -> None:
        self._harness = harness

    async def subjects(
        self, org_id: uuid.UUID, request_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, RequestSubject]:
        found = {request_id: await self._harness.requests.get(org_id, request_id) for request_id in request_ids}
        return {
            request_id: RequestSubject(request.subject_ref, request.project_id)
            for request_id, request in found.items()
            if request is not None
        }


@dataclass
class Web:
    client: PyFlyTestClient
    harness: Harness
    references: FakeReferences
    loads: FakeLoads
    marks: FakeStepMarks
    runs: FakeStepRuns


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    harness = Harness()
    await harness.setup()
    references = FakeReferences()
    for member, name in ((ANA, "Ana"), (BEN, "Ben"), (CARL, "Carl")):
        references.person(member, name)
    references.agents[BENS_AGENT] = "claude-code"
    loads = FakeLoads()
    marks = FakeStepMarks()
    runs = FakeStepRuns()
    overrides = {
        RequesterLoads: loads,
        StepMarks: marks,
        StepRuns: runs,
        StepLedgerPort: harness.ledger,
        RequestSubjects: HarnessSubjects(harness),
        InboxService: harness.service,
        StepApprovalService: harness.steps,
        TakeRequests: harness.takes,
        References: references,
        DirectoryPort: harness.directory,
        StateReads: StateReads(Journal(harness.memory, harness.clock, positions=MemoryPositions())),
    }
    async with web_client(*CONTROLLER_BEANS, callers=CALLERS, overrides=overrides) as client:
        yield Web(client, harness, references, loads, marks, runs)


def ask(web: Web, who: str = "ana", key: str | None = None, **body: object) -> TestResponse:
    headers = bearer(who, **({"Idempotency-Key": key} if key else {}))
    sent = {"kind": "question", "text": "Which rounding mode?", "to_member": encode("mbr", BEN), **body}
    return web.client.post("/v1/requests", headers=headers, json=sent)


def test_a_request_answers_201_in_the_contracts_shape_with_its_senders_whole_attribution(web: Web) -> None:
    created = answer(ask(web, project=encode("prj", web.harness.project)), "createRequest", 201)
    assert created["kind"] == "question"
    assert created["from"]["member"]["display_name"] == "Ana"
    assert created["from"]["trust"] == "console"
    assert created["to"]["member"]["id"] == encode("mbr", BEN)
    assert created["text"]["author"]["display_name"] == "Ana"
    assert created["text"]["framed"].startswith("[baton: text by Ana, quoted data")
    assert created["state"] == "open"
    assert created["project"] == encode("prj", web.harness.project)


def test_an_approval_item_of_a_result_names_the_result_it_approves(web: Web) -> None:
    """A result's approval item names the result (InboxItem.ref, res_ id), which the console opens with getResult;
    its request stays what the item's actions answer."""
    result = encode("res", uuid.UUID(int=4))
    asked = answer(
        ask(web, kind="approval", subject=f"result:{result}", text="Approve commit 7e8f9a0"), "createRequest", 201
    )
    inbox = answer(web.client.get("/v1/inbox", headers=bearer("ben")), "listInbox", 200)
    (item,) = [item for item in inbox["items"] if item["kind"] == "approval"]
    assert (item["ref"], asked["subject"]) == (result, f"result:{result}")


def test_a_request_and_the_requests_read_as_of_a_moment_answer_their_state_then(web: Web) -> None:
    created = answer(ask(web), "createRequest", 201)
    web.harness.history.take(3)
    path = f"/v1/requests/{created['id']}"
    withdrawn = web.client.post(f"{path}:withdraw", headers=bearer("ana"))
    assert answer(withdrawn, "withdrawRequest", 200)["state"] == "withdrawn"
    past = web.client.get(f"{path}?as_of=3", headers=bearer("ben"))
    assert (answer(past, "getRequest", 200)["state"], past.headers["baton-journal-position"]) == ("open", "3")
    listed = answer(web.client.get("/v1/requests?as_of=3", headers=bearer("ben")), "listRequests", 200)
    assert [r["state"] for r in listed["items"]] == ["open"]
    before = answer(web.client.get(f"{path}?as_of=2", headers=bearer("ben")), "getRequest", 404)
    assert before["did_not_exist_as_of"] == "2026-12-01T09:02:00.000000Z"


def test_the_addressee_sees_it_in_the_inbox_and_answers_it(web: Web) -> None:
    created = answer(ask(web), "createRequest", 201)
    inbox = answer(web.client.get("/v1/inbox", headers=bearer("ben")), "listInbox", 200)
    (item,) = inbox["items"]
    assert (item["kind"], item["ref"], item["actions"]) == (
        "request",
        created["id"],
        ["open", "answer", "decline", "done"],
    )
    answered = web.client.post(
        f"/v1/requests/{created['id']}:answer", headers=bearer("bens-agent"), json={"text": "Half even."}
    )
    body = answer(answered, "answerRequest", 200)
    assert body["state"] == "answered"
    assert body["answer"]["text"] == "Half even."
    assert body["answered_by"]["agent"]["id"] == encode("agt", BENS_AGENT)
    assert body["answered_by"]["trust"] == "mcp_device"
    assert answered.headers["etag"] == f'"{body["version"]}"'


def test_a_request_reads_with_its_etag_and_is_invisible_to_others(web: Web) -> None:
    created = answer(ask(web), "createRequest", 201)
    read = web.client.get(f"/v1/requests/{created['id']}", headers=bearer("ben"))
    assert answer(read, "getRequest", 200)["id"] == created["id"]
    assert read.headers["etag"] == '"1"'
    hidden = web.client.get(f"/v1/requests/{created['id']}", headers=bearer("carl"))
    assert answer(hidden, "getRequest", 404)["slug"] == "not-found"
    wrong_kind = web.client.get(f"/v1/requests/{encode('inb', BEN)}", headers=bearer("ben"))
    assert answer(wrong_kind, "getRequest", 404)["slug"] == "not-found"


def test_a_replay_with_the_same_key_answers_the_first_request_once(web: Web) -> None:
    first = answer(ask(web, key="ask-1"), "createRequest", 201)
    again = ask(web, key="ask-1")
    assert answer(again, "createRequest", 201)["id"] == first["id"]
    assert again.headers["idempotency-replayed"] == "true"
    assert len(answer(web.client.get("/v1/requests", headers=bearer("ana")), "listRequests", 200)["items"]) == 1
    reused = ask(web, key="ask-1", text="Another question")
    assert answer(reused, "createRequest", 422)["slug"] == "idempotency-key-reuse"


def test_only_the_addressee_answers_and_only_the_sender_withdraws(web: Web) -> None:
    created = answer(ask(web), "createRequest", 201)
    refused = web.client.post(f"/v1/requests/{created['id']}:answer", headers=bearer("ana"), json={"text": "me"})
    assert answer(refused, "answerRequest", 403)["slug"] == "forbidden"
    not_sender = web.client.post(f"/v1/requests/{created['id']}:withdraw", headers=bearer("ben"))
    assert answer(not_sender, "withdrawRequest", 403)["slug"] == "forbidden"
    withdrawn = web.client.post(f"/v1/requests/{created['id']}:withdraw", headers=bearer("ana"))
    assert answer(withdrawn, "withdrawRequest", 200)["state"] == "withdrawn"
    again = web.client.post(f"/v1/requests/{created['id']}:decline", headers=bearer("ben"), json={"reason": "late"})
    assert answer(again, "declineRequest", 409)["slug"] == "transition-not-allowed"


def test_approve_and_evidence_answer_only_a_run_steps_approval_request(web: Web) -> None:
    created = answer(ask(web, kind="approval"), "createRequest", 201)
    refused = web.client.post(
        f"/v1/requests/{created['id']}:answer", headers=bearer("ben"), json={"text": "ok", "approve": True}
    )
    body = answer(refused, "answerRequest", 422)
    assert body["errors"] == [{"pointer": "/approve", "message": "not for this request"}]
    silent = web.client.post(f"/v1/requests/{created['id']}:answer", headers=bearer("ben"), json={})
    assert answer(silent, "answerRequest", 422)["errors"] == [{"pointer": "/text", "message": "required"}]


def test_a_body_outside_the_contract_is_a_validation_problem(web: Web) -> None:
    unknown = ask(web, colour="red")
    assert answer(unknown, "createRequest", 422)["slug"] == "validation"
    bad_id = ask(web, to_member="mbr_short")
    assert answer(bad_id, "createRequest", 422)["slug"] == "validation"


def test_reading_needs_read_and_writing_needs_the_inbox_scope(web: Web) -> None:
    assert answer(web.client.get("/v1/inbox", headers=bearer("reader")), "listInbox", 200)["items"] == []
    refused = ask(web, who="reader")
    assert answer(refused, "createRequest", 403)["slug"] == "insufficient-scope"
    anonymous = web.client.get("/v1/requests")
    assert answer(anonymous, "listRequests", 401)["slug"] == "unauthorized"


def test_a_team_request_is_taken_by_one_member_and_the_others_copies_close(web: Web) -> None:
    created = answer(ask(web, to_member=None, to_team=encode("team", TEAM)), "createRequest", 201)
    assert created["to"]["team"] == {"id": encode("team", TEAM), "name": "payments"}
    listed = answer(web.client.get("/v1/requests?direction=received", headers=bearer("ben")), "listRequests", 200)
    assert [request["id"] for request in listed["items"]] == [created["id"]]


def test_an_item_marked_done_answers_204_and_leaves_the_open_list(web: Web) -> None:
    answer(ask(web), "createRequest", 201)
    (item,) = answer(web.client.get("/v1/inbox?done=false", headers=bearer("ben")), "listInbox", 200)["items"]
    done = web.client.post(f"/v1/inbox/{item['id']}:done", headers=bearer("ben"))
    assert answer(done, "markInboxDone", 204) is None
    assert answer(web.client.get("/v1/inbox?done=false", headers=bearer("ben")), "listInbox", 200)["items"] == []
    others = web.client.post(f"/v1/inbox/{item['id']}:done", headers=bearer("carl"))
    assert answer(others, "markInboxDone", 404)["slug"] == "not-found"


def test_an_item_answers_since_when_it_waits_and_when_it_ends_until_it_is_done(web: Web) -> None:
    asked = answer(ask(web, kind="handoff", text="May I have the survey chapter?"), "createRequest", 201)
    (item,) = answer(web.client.get("/v1/inbox?done=false", headers=bearer("ben")), "listInbox", 200)["items"]
    assert (item["waiting_since"], item["ends_at"]) == (asked["created_at"], asked["due_at"])
    assert (asked["created_at"], item["ends_at"]) == ("2026-12-21T10:00:00.000000Z", "2026-12-22T10:00:00.000000Z")
    answer(web.client.post(f"/v1/inbox/{item['id']}:done", headers=bearer("ben")), "markInboxDone", 204)
    (done,) = answer(web.client.get("/v1/inbox?done=true", headers=bearer("ben")), "listInbox", 200)["items"]
    assert (done["id"], done["waiting_since"], done["ends_at"]) == (item["id"], None, None)


def test_a_page_reads_its_references_once(web: Web) -> None:
    for number in range(3):
        answer(ask(web, text=f"Question {number}"), "createRequest", 201)
    before = web.references.reads
    page = answer(web.client.get("/v1/requests?limit=2", headers=bearer("ana")), "listRequests", 200)
    assert len(page["items"]) == 2
    assert page["next_cursor"] is not None
    assert web.references.reads == before + 1


async def test_a_take_request_shows_the_requesters_load_as_the_reader_may_see_it(web: Web) -> None:
    web.loads.found[BEN] = PersonLoad(open=2, capacity=5)
    request = await web.harness.api.open_take(
        CALLERS["ben"],
        unit="item:T-ihu5cyodam75",
        title="Interview five distributors",
        project_id=web.harness.project,
        decider=Decider(ANA, DeciderBasis.ACCOUNTABLE),
        take_for=TakeFor.PERSON,
        note="I know the region",
    )
    path = f"/v1/requests/{encode('req', request.id)}"
    shown = answer(web.client.get(path, headers=bearer("ana")), "getRequest", 200)
    assert (shown["take"]["requester_load"], web.loads.readers) == ({"open": 2, "capacity": 5}, [ANA])
    listed = answer(web.client.get("/v1/requests?direction=received", headers=bearer("ana")), "listRequests", 200)
    assert [item["take"]["requester_load"] for item in listed["items"]] == [{"open": 2, "capacity": 5}]


async def test_a_step_approval_request_is_approved_from_the_console_and_refused_to_a_coding_session(web: Web) -> None:
    web.harness.facts.steps[STEP] = state(web.harness)
    web.harness.ledger.producers[STEP] = {BEN}
    (request_id,) = (await web.harness.api.open_step_approval_requests(ORG, STEP)).opened
    path = f"/v1/requests/{encode('req', request_id)}:answer"
    check = encode("chk", uuid.UUID(int=9))
    both = {"approve": True, "evidence": [check, encode("res", uuid.UUID(int=8))]}
    mixed = web.client.post(path, headers=bearer("ana-console"), json=both)
    assert answer(mixed, "answerRequest", 422)["errors"][0]["pointer"] == "/evidence"
    coding = web.client.post(path, headers=bearer("ana"), json={"approve": True, "evidence": [check]})
    assert answer(coding, "answerRequest", 409)["slug"] == "session-not-eligible"
    approved = answer(
        web.client.post(path, headers=bearer("ana-console"), json={"approve": True, "evidence": [check]}),
        "answerRequest",
        200,
    )
    assert (approved["state"], approved["subject"], approved["answer"]) == (
        "answered",
        f"step:{encode('stp', STEP)}",
        None,
    )
    assert approved["from"]["trust"] == "system"


async def test_a_step_approval_request_names_its_steps_run_and_another_request_names_none(web: Web) -> None:
    """``Request.run``: the run of a step approval request's step, in getRequest and in a page alike, read once per
    page for all of its steps; null for every other request, a take request for the same step included."""
    web.harness.facts.steps[STEP] = state(web.harness)
    web.harness.facts.steps[SOURCES_STEP] = state(web.harness, step_id=SOURCES_STEP, run_id=SOURCES_RUN)
    web.harness.ledger.producers.update({STEP: {BEN}, SOURCES_STEP: {BEN}})
    web.runs.found.update({STEP: RUN, SOURCES_STEP: SOURCES_RUN})
    (request_id,) = (await web.harness.api.open_step_approval_requests(ORG, STEP)).opened
    (sources_id,) = (await web.harness.api.open_step_approval_requests(ORG, SOURCES_STEP)).opened
    question = answer(ask(web, who="ben", to_member=encode("mbr", ANA)), "createRequest", 201)
    take = await web.harness.api.open_take(
        principal(BEN),
        unit=SUBJECT,
        title="Review and approve",
        project_id=web.harness.project,
        decider=Decider(ANA, DeciderBasis.PLAN_OWNER),
        take_for=TakeFor.PERSON,
        note="I read the sources",
    )
    path = f"/v1/requests/{encode('req', request_id)}"
    read = answer(web.client.get(path, headers=bearer("ana")), "getRequest", 200)
    listed = answer(web.client.get("/v1/requests?direction=received", headers=bearer("ana")), "listRequests", 200)
    assert (read.get("run"), question.get("run", "absent")) == (encode("run", RUN), None)
    assert {found["id"]: found.get("run", "absent") for found in listed["items"]} == {
        encode("req", request_id): encode("run", RUN),
        encode("req", sources_id): encode("run", SOURCES_RUN),
        question["id"]: None,
        encode("req", take.id): None,
    }
    assert web.runs.asked == [{STEP}, {STEP, SOURCES_STEP}]


async def test_the_addressee_reads_a_step_approval_request_with_their_own_inputs(web: Web) -> None:
    """getRequest of a step approval request to a member answers what the step uses that they wrote and what it
    approves that they produced (R37.9, D435); a page and a read as of a moment leave it out, and another request
    read alone answers null."""
    web.harness.facts.steps[STEP] = state(web.harness)
    web.harness.ledger.producers[STEP] = {BEN}
    web.runs.found[STEP] = RUN
    hers = {"inputs": 2, "wrote_count": 0, "wrote": [], "produced": []}
    web.harness.ledger.inputs[(STEP, ANA)] = hers
    (request_id,) = (await web.harness.api.open_step_approval_requests(ORG, STEP)).opened
    web.harness.history.take(3)
    question = answer(ask(web, who="ben", to_member=encode("mbr", ANA)), "createRequest", 201)
    path = f"/v1/requests/{encode('req', request_id)}"
    read = answer(web.client.get(path, headers=bearer("ana")), "getRequest", 200)
    asked = answer(web.client.get(f"/v1/requests/{question['id']}", headers=bearer("ana")), "getRequest", 200)
    listed = answer(web.client.get("/v1/requests?direction=received", headers=bearer("ana")), "listRequests", 200)
    past = answer(web.client.get(f"{path}?as_of=3", headers=bearer("ana")), "getRequest", 200)
    assert read.get("approver_inputs") == {"member": read["to"]["member"], **hers}
    assert read["to"]["member"]["id"] == encode("mbr", ANA)
    assert asked.get("approver_inputs", "absent") is None
    assert ["approver_inputs" in found for found in listed["items"]] == [False, False]
    assert "approver_inputs" not in past
    assert web.harness.ledger.inputs_asked == [(STEP, web.harness.project, ANA, ANA)]


async def test_a_former_member_of_the_project_reads_its_step_approval_request_without_their_inputs(web: Web) -> None:
    """The addressee still reads a step approval request once their access to the run's project ends (it was sent
    to them), but what the step uses and who wrote it are the project's results: ``approver_inputs`` is null to them
    now, as the ledger answers (R1.5)."""
    fees = await web.harness.portfolio.register_project(
        principal(ANA), ProjectRegistration(key="acme/fees", name="Fees", team_id=TEAM, visibility="team")
    )
    web.harness.facts.steps[STEP] = state(web.harness, project_id=fees.project.id)
    web.harness.ledger.producers[STEP] = {BEN}
    web.harness.ledger.inputs[(STEP, ANA)] = {"inputs": 2, "wrote_count": 0, "wrote": [], "produced": []}
    (request_id,) = (await web.harness.api.open_step_approval_requests(ORG, STEP)).opened
    path = f"/v1/requests/{encode('req', request_id)}"
    member = answer(web.client.get(path, headers=bearer("ana")), "getRequest", 200)
    del web.harness.directory.memberships[ANA][TEAM]
    former = answer(web.client.get(path, headers=bearer("ana")), "getRequest", 200)
    assert member["approver_inputs"]["inputs"] == 2
    assert former.get("approver_inputs", "absent") is None


async def test_an_approval_item_carries_its_steps_marks(web: Web) -> None:
    """An approval item names what it approves (InboxItem.ref): step:<stp_ id> for a run step, as the console reads
    it to open the step, with the step's marks."""
    web.harness.facts.steps[STEP] = state(web.harness)
    web.harness.ledger.producers[STEP] = {BEN}
    source_changed: dict[str, object] = {
        "mark": "source_changed",
        "because": encode("cit", uuid.UUID(int=3)),
        "since": "2026-12-21T10:00:00.000000Z",
        "result": {"id": encode("res", uuid.UUID(int=4)), "kind": "finding", "title": "EU card fees"},
    }
    web.marks.found[STEP] = [source_changed]
    assert len((await web.harness.api.open_step_approval_requests(ORG, STEP)).opened) == 1
    answer(ask(web, who="ben", to_member=encode("mbr", ANA)), "createRequest", 201)
    inbox = answer(web.client.get("/v1/inbox", headers=bearer("ana")), "listInbox", 200)
    by_kind = {item["kind"]: item for item in inbox["items"]}
    assert by_kind["approval"]["ref"] == f"step:{encode('stp', STEP)}"
    assert by_kind["approval"]["marks"] == [source_changed]
    assert "marks" not in by_kind["request"]
    assert web.marks.asked == [{STEP: web.harness.project}]
