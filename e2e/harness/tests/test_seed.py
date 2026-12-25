"""The demo world seed builds the console's Acme on a real server, through the API only, and only once.

One server of its own (PostgreSQL in a container of its own, a Keycloak realm of its own) holds the demo world. The
module's fixture first runs the seed until it crashes halfway, then runs it again to complete the world; the tests
read the world back through the API as its people and check what a second run does.
"""

from __future__ import annotations

import os
import secrets
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from e2e.harness.errors import FeatureMissingError
from e2e.harness.keycloak import Keycloak, Person
from e2e.harness.postgres import NATIVE_URL_VARIABLE, postgres_17
from e2e.harness.seed import (
    AGENT_BY_KEY,
    AGENTS,
    CLAIMS,
    CORPUS,
    FINDINGS,
    ITEM_TYPES,
    ITEMS,
    PEOPLE,
    PLAN_ITEMS,
    PROJECTS,
    SESSIONS,
    STUDY_RESULTS,
    TEAMS,
    WIP_LIMITS,
    DemoPasswords,
    DemoWorld,
    SeedReport,
    Target,
    demo_accounts,
    demo_server,
    every,
    heartbeat,
    main,
    seed_demo_world,
)
from e2e.harness.server import ServerSettings

HALFWAY = "project EU fee launch"


class CrashError(RuntimeError):
    """The seed's process dies here."""


@dataclass
class Seeded:
    target: Target
    interrupted: SeedReport
    world: DemoWorld


@pytest.fixture(scope="module")
def target(keycloak_server: Keycloak, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Target]:
    if os.environ.get(NATIVE_URL_VARIABLE):
        pytest.skip("the demo server needs a PostgreSQL cluster of its own; the native one holds the suite's roles")
    logs = tmp_path_factory.mktemp("demo-world")
    with postgres_17() as postgres, demo_server(postgres, keycloak_server, logs) as served:
        yield served


@pytest.fixture(scope="module")
def seeded(target: Target) -> Seeded:
    interrupted = SeedReport()

    def crash_after_the_first_project(line: str) -> None:
        if not line.startswith("created"):
            return
        interrupted.created.append(line)
        if line.endswith(HALFWAY):
            raise CrashError(line)

    with pytest.raises(CrashError):
        seed_demo_world(target, log=crash_after_the_first_project)
    return Seeded(target, interrupted, seed_demo_world(target))


def _names(records: list[dict[str, Any]], key: str = "display_name") -> set[str]:
    return {str(record[key]) for record in records}


def _needs(world: DemoWorld, operation: str) -> None:
    """Fail with the server's own refusal when it refused ``operation`` in this run."""
    refused = [why for what, why in world.report.refused if what.split(" ", 1)[0] == operation]
    if refused:
        raise FeatureMissingError(f"{operation} is refused by the server: {refused[0]}")


def test_the_people_and_their_teams_are_the_consoles(seeded: Seeded) -> None:
    world = seeded.world
    admin = world.api("omar")
    members = list(every(admin, "listMembers"))
    assert _names(members) == {seed.name for seed in PEOPLE.values()}
    teams = {team["name"]: team for team in every(admin, "listTeams")}
    for name, roster in TEAMS.values():
        detail = admin.call("getTeam", path={"teamId": teams[name]["id"]}).expect(200).json()
        roles = {entry["member"]["display_name"]: entry["role"] for entry in detail["members"]}
        assert roles == {PEOPLE[person].name: role for person, role in roster.items()}


def test_the_new_organization_has_the_built_in_item_types(seeded: Seeded) -> None:
    types = seeded.world.api("omar").call("listItemTypes").expect(200).body
    if not types:
        raise FeatureMissingError("listItemTypes answers [] right after bootstrap: the built-ins are not loaded")
    assert {base for _, _, base in ITEM_TYPES.values()} <= {str(one["key"]) for one in types}


def test_each_person_has_capabilities_capacity_and_raj_is_away(seeded: Seeded) -> None:
    world = seeded.world
    for key, seed in PEOPLE.items():
        if not seed.capabilities:
            continue
        member = world.api(key).call("getMember", path={"memberId": world.members[key]}).expect(200).json()
        assert sorted(member["capabilities"]) == sorted(seed.capabilities), seed.name
        if seed.capacity is not None:
            assert member["capacity"] == seed.capacity, seed.name
    away = list(every(world.api("raj"), "listAwayPeriods", path={"memberId": world.members["raj"]}))
    assert [(period["starts_on"], period["ends_on"]) for period in away] == [("2026-12-23", "2027-01-06")]


def test_non_code_projects_come_first_with_their_sources_and_milestones(seeded: Seeded) -> None:
    world = seeded.world
    api = world.api("lea")
    projects = sorted(every(api, "listProjects"), key=lambda project: str(project["created_at"]))
    assert [project["name"] for project in projects] == ["EU fee launch", "Fee pricing study", "Payments"]
    for seed in PROJECTS:
        bound = api.call("listBindings", path={"projectId": world.projects[seed.key]}).expect(200).body
        assert sorted(one["source"]["kind"] for one in bound) == sorted(source.kind for source in seed.sources)
        milestones = every(api, "listMilestones", path={"projectId": world.projects[seed.key]})
        assert {(one["name"], one["due_date"]) for one in milestones} == set(seed.milestones)


def test_every_agent_names_its_person_and_keeps_its_capabilities(seeded: Seeded) -> None:
    world = seeded.world
    for agent in AGENTS:
        listed = every(world.api(agent.person), "listAgents", member=world.members[agent.person])
        found = next(one for one in listed if one["id"] == world.agents[agent.key])
        assert (found["label"], found["member"]["display_name"]) == (agent.label, PEOPLE[agent.person].name)
        assert found["capacity"] == agent.capacity
        assert sorted(found["capabilities"]) == sorted(agent.capabilities), agent.key


def test_the_live_agents_work_in_claude_chatgpt_claude_code_and_codex(seeded: Seeded) -> None:
    world = seeded.world
    hosts = set()
    for seed in SESSIONS:
        person = next(agent.person for agent in AGENTS if agent.key == seed.agent)
        session = world.api(person).call("getSession", path={"sessionId": world.sessions[seed.key]}).expect(200).json()
        hosts.add(session["host_kind"])
    assert hosts == {"mcp:claude-ai", "mcp:chatgpt", "claude-code", "codex"}
    sheet = world.api("ben").call("getSession", path={"sessionId": world.sessions["ses-ben-sheet"]}).expect(200).json()
    assert (sheet["host_kind"], sheet["agent"]["label"]) == ("mcp:chatgpt", "ChatGPT")


def test_a_chat_runs_its_session_on_its_connector_as_a_chat_starts_it(seeded: Seeded) -> None:
    """A chat opens its session with the MCP tool baton_session, which stays on the connector; a REST start on the
    same connector token is a cloud start (Claude Code on the web), which the console names "… on the web"."""
    world = seeded.world
    chats = [seed for seed in SESSIONS if AGENT_BY_KEY[seed.agent].device is None]
    seen = {}
    for seed in chats:
        person = AGENT_BY_KEY[seed.agent].person
        session = world.api(person).call("getSession", path={"sessionId": world.sessions[seed.key]}).expect(200).json()
        seen[seed.key] = (session["device"]["kind"], session["surface"])
    surfaces = {"mcp:claude-ai": "claude.ai", "mcp:chatgpt": "ChatGPT"}
    assert seen == {seed.key: ("connector", surfaces[AGENT_BY_KEY[seed.agent].host_kind]) for seed in chats}


def test_every_session_works_at_a_source_and_a_part_of_it(seeded: Seeded) -> None:
    world = seeded.world
    for seed in SESSIONS:
        person = next(agent.person for agent in AGENTS if agent.key == seed.agent)
        session = world.api(person).call("getSession", path={"sessionId": world.sessions[seed.key]}).expect(200).json()
        assert session["state"] in {"active", "idle"}, seed.key
        assert session["place"]["source"]["id"] == world.sources[seed.source], seed.key
        if seed.part is None:
            assert session["place"]["part"] is None, seed.key
        else:
            part = session["place"]["part"]
            assert (part["kind"], part["label"]) == seed.part, seed.key


def test_a_heartbeat_keeps_every_agent_session_active_as_its_agent_would(seeded: Seeded) -> None:
    world = seeded.world
    answered = heartbeat(world)
    assert answered == dict.fromkeys(sorted(seed.key for seed in SESSIONS), 200)
    states = {}
    for seed in SESSIONS:
        person = AGENT_BY_KEY[seed.agent].person
        session = world.api(person).call("getSession", path={"sessionId": world.sessions[seed.key]}).expect(200).json()
        states[seed.key] = session["state"]
    assert states == dict.fromkeys(sorted(states), "active")


def test_claims_hold_two_sections_of_the_report_a_sheet_and_a_folder(seeded: Seeded) -> None:
    world = seeded.world
    held = {}
    for seed in CLAIMS:
        claim = world.api("lea").call("getClaim", path={"claimId": world.claims[seed.key]}).expect(200).json()
        held[seed.key] = (claim["state"], claim["resource"]["kind"], (claim["resource"].get("part") or {}).get("label"))
    assert held == {
        "market": ("granted", "doc_part", "2 Market size"),
        "fees": ("granted", "doc_part", "3 Fees by country"),
        "sheet": ("granted", "doc", None),
        "drafts": ("granted", "path", None),
        "api": ("granted", "path", None),
        "refunds-doc": ("granted", "path", None),
        "users-wait": ("waiting", "path", None),
        "export": ("granted", "path", None),
        "europe": ("granted", "doc_part", "Market sizing/Europe"),
        "eu-question": ("granted", "named", None),
    }


def test_lea_finds_the_handoff_and_the_requests_in_her_inbox(seeded: Seeded) -> None:
    inbox = list(every(seeded.world.api("lea"), "listInbox"))
    kinds = sorted(str(entry["kind"]) for entry in inbox)
    assert kinds.count("handoff") == 2
    assert kinds.count("request") >= 3


def test_ana_hands_refunds_api_to_lea_with_its_run_and_the_claims_ben_waits_behind(seeded: Seeded) -> None:
    world = seeded.world
    lea = world.api("lea")
    payments = world.projects["acme/payments"]
    pending = [
        one for one in every(lea, "listHandoffs", project=payments, direction="received") if one["state"] == "proposed"
    ]
    assert len(pending) == 1, world.report.refused
    handoff = pending[0]
    assert handoff["sender"]["member"]["id"] == world.members["ana"]
    assert sorted(tuple(claim["resource"]["patterns"]) for claim in handoff["claims"]) == [
        ("docs/refunds.md",),
        ("src/api/**",),
    ]
    run = lea.call("getRun", path={"runId": handoff["runs"][0]}).expect(200).json()
    assert (run["goal"]["text"], run["state"]) == ("Refunds split", "running")
    item = lea.call("getItem", path={"itemId": handoff["items"][0]}).expect(200).json()
    assert (item["title"], item["project"]["id"]) == ("Refunds API", payments)
    waiting = lea.call("getClaim", path={"claimId": world.claims["users-wait"]}).expect(200).json()
    assert (waiting["state"], waiting["queue_position"], waiting["resource"]["patterns"]) == (
        "waiting",
        1,
        ["src/api/users.py"],
    )


def test_cara_asks_lea_to_hand_over_her_claim_on_the_ledger_export(seeded: Seeded) -> None:
    world = seeded.world
    lea = world.api("lea")
    assert "export" in world.claims, world.report.refused
    export = lea.call("getClaim", path={"claimId": world.claims["export"]}).expect(200).json()
    assert (export["state"], export["resource"]["patterns"]) == ("granted", ["src/ledger/export.py"])
    asks = [
        one for one in every(lea, "listRequests", direction="received") if one["subject"] == f"claim:{export['id']}"
    ]
    assert [(one["kind"], one["from"]["member"]["id"], one["state"]) for one in asks] == [
        ("handoff", world.members["cara"], "open")
    ]


def test_lea_hands_the_study_to_ben_whose_claude_cowork_works_in_its_document(seeded: Seeded) -> None:
    world = seeded.world
    ben = world.api("ben")
    study = world.projects["acme/fee-pricing"]
    pending = [
        one for one in every(ben, "listHandoffs", project=study, direction="received") if one["state"] == "proposed"
    ]
    assert [one["sender"]["member"]["id"] for one in pending] == [world.members["lea"]], world.report.refused
    carried = sorted(
        (claim["resource"]["kind"], claim["resource"].get("named") or claim["resource"]["part"]["label"])
        for claim in pending[0]["claims"]
    )
    assert carried == [("doc_part", "Market sizing/Europe"), ("named", "question:eu-fees-de")]
    section = next(claim for claim in pending[0]["claims"] if claim["resource"]["kind"] == "doc_part")
    assert section["resource"]["document"].endswith("/EU%20fee%20study.docx")
    cowork = [
        one
        for one in every(ben, "listSessions", member=world.members["ben"], project=study, live="true")
        if (one.get("agent") or {}).get("label") == "Claude Cowork"
    ]
    # The console gives a handoff's documents to the chat that works in their source.
    assert [one["place"]["source"]["id"] for one in cowork] == [section["source"]["id"]]


def test_ben_asks_lea_to_approve_his_commit_7e8f9a0_with_its_two_passed_checks(seeded: Seeded) -> None:
    world = seeded.world
    lea = world.api("lea")
    # Lea's approvals of results: Ana's request to approve a plan version is about a plan, not a result.
    asks = [
        one
        for one in every(lea, "listRequests", direction="received")
        if one["kind"] == "approval" and not str(one["subject"]).startswith("plan:")
    ]
    assert [(one["from"]["member"]["id"], one["state"], one["project"]) for one in asks] == [
        (world.members["ben"], "open", world.projects["acme/payments"])
    ], world.report.refused
    kind, result_id = str(asks[0]["subject"]).split(":", 1)
    assert kind == "result"
    result = lea.call("getResult", path={"resultId": result_id}).expect(200).json()
    details = result["details"]
    assert (result["kind"], details["sha"][:7], details["branch"], result["source"], result["state"]) == (
        "commit",
        "7e8f9a0",
        "fix/jpy",
        "observed",
        "passed",
    )
    # The server keeps a command's program and subcommands only; both commands are those whole.
    assert sorted((check["command"], check["outcome"]) for check in result["checks"]) == [
        ("ruff check", "passed"),
        ("uv run pytest", "passed"),
    ]
    approvals = [entry["ref"] for entry in every(lea, "listInbox") if entry["kind"] == "approval"]
    assert [ref for ref in approvals if ref.startswith("res_")] == [result_id]


def test_the_board_holds_the_launch_items_in_every_state_with_limits(seeded: Seeded) -> None:
    world = seeded.world
    _needs(world, "createItem")
    board = world.api("lea").call("getBoard", query={"project": world.projects["acme/eu-fee-launch"]}).expect(200)
    columns = {column["state"]: column for column in board.json()["columns"]}
    counts = {state: int(columns[state]["count"]) for state in columns}
    expected: dict[str, int] = {}
    for item in ITEMS:
        expected[item.state] = expected.get(item.state, 0) + 1
    assert {state: counts.get(state, 0) for state in expected} == expected, world.report.refused
    assert {state: columns[state].get("limit") for state in WIP_LIMITS} == WIP_LIMITS


def test_the_plan_has_its_owner_its_items_and_a_take_request(seeded: Seeded) -> None:
    world = seeded.world
    _needs(world, "createItem")
    assert world.plan is not None
    api = world.api("lea")
    plan = api.call("getPlan", path={"planId": world.plan}).expect(200).json()
    assert plan["owner"]["id"] == world.members["lea"]
    work = api.call("getPlanWork", path={"planId": world.plan}).expect(200).json()
    titles = {str(unit["title"]) for unit in work["units"]}
    assert titles == set(PLAN_ITEMS)
    take = api.call("getItem", path={"itemId": world.items["Source review for FR fees"]}).expect(200).json()
    assert take["take_requests_open"] == 1


def test_ana_asks_lea_to_approve_version_5_of_the_refunds_redesign_spec(seeded: Seeded) -> None:
    world = seeded.world
    lea = world.api("lea")
    payments = world.projects["acme/payments"]
    specs = [one for one in every(lea, "listPlans", project=payments) if one["title"] == "Refunds redesign"]
    assert [(one["kind"], one["version"], one["state"]) for one in specs] == [("spec", 5, "draft")]
    spec = specs[0]["id"]
    revisions = sorted(every(lea, "listPlanRevisions", path={"planId": spec}), key=lambda one: one["version"])
    # Lea approved version 3, which wrote version 4 with the same body; Ana's version 5 adds partial refunds.
    assert [(one["version"], one["reason"]["text"], one["body_changed"]) for one in revisions] == [
        (1, "First draft", True),
        (2, "Requirements for currencies", True),
        (3, "Retry rule", True),
        (4, "Ready for approval", False),
        (5, "Add partial refunds", True),
    ]
    authors = [world.members[who] for who in ("ana", "ana", "ana", "lea", "ana")]
    assert [one["attribution"]["member"]["id"] for one in revisions] == authors
    asks = [one for one in every(lea, "listRequests", direction="received") if one["subject"] == f"plan:{spec}@5"]
    assert [(one["kind"], one["from"]["member"]["id"], one["state"]) for one in asks] == [
        ("approval", world.members["ana"], "open")
    ]


def test_the_study_cites_its_corpus_in_findings_and_has_a_deck_and_a_dataset_version(seeded: Seeded) -> None:
    world = seeded.world
    api = world.api("ana")
    entries = every(api, "listCorpusEntries", path={"sourceId": world.sources["benchmarks"]})
    assert {str(entry["title"]) for entry in entries} == {title for title, _ in CORPUS}
    _needs(world, "recordFinding")
    _needs(world, "recordResult")
    findings = list(every(api, "listFindings", project=world.projects["acme/fee-pricing"]))
    assert len(findings) == len(FINDINGS)
    assert all(finding["citations"] for finding in findings)
    kinds = {str(result["kind"]) for result in every(api, "listResults", project=world.projects["acme/fee-pricing"])}
    assert kinds == {"finding", *(kind for kind, _ in STUDY_RESULTS)}


def test_a_run_that_crashed_halfway_is_completed_by_the_next(seeded: Seeded) -> None:
    created_first = [line.removeprefix("created").strip() for line in seeded.interrupted.created]
    assert created_first[-1] == HALFWAY
    assert HALFWAY not in seeded.world.report.created
    assert "project Fee pricing study" in seeded.world.report.created


def test_a_second_run_changes_nothing_and_says_so(seeded: Seeded) -> None:
    world = seeded.world

    def snapshot() -> dict[str, int]:
        lea, ana = world.api("lea"), world.api("ana")
        return {
            "members": len(list(every(lea, "listMembers"))),
            "projects": len(list(every(lea, "listProjects"))),
            "devices of Ana": len(list(every(ana, "listDevices"))),
            "agents of Ana": len(list(every(ana, "listAgents", member=world.members["ana"]))),
            # A console sign-in is a visit the server keeps as a session of agent ``direct``; each run signs its
            # people in again, so only the agents' sessions are the world's.
            "live agent sessions": sum(
                1 for one in every(lea, "listSessions", live="true") if one["host_kind"] != "direct"
            ),
            "live claims": len(list(every(lea, "listClaims", live="true"))),
            "inbox of Lea": len(list(every(lea, "listInbox"))),
        }

    before = snapshot()
    again = seed_demo_world(seeded.target)
    assert (again.report.created, again.report.refused) == ([], [])
    assert "nothing changed" in again.report.summary()
    assert snapshot() == before
    # the rerun counts every record of the world, each as already there: the same total as the run that made them
    first = world.report
    assert len(again.report.existing) == len(first.created) + len(first.existing), sorted(
        set(first.created + first.existing) ^ set(again.report.existing)
    )


def test_a_report_without_creations_says_nothing_changed() -> None:
    report = SeedReport()
    report.note("exists", "team Payments")
    assert report.summary().splitlines() == [
        "created 0, already there 1, refused 0",
        "nothing changed: the demo world was already complete",
    ]
    report.note("created", "team Ledger")
    assert "nothing changed" not in report.summary()


def test_demo_passwords_are_random_kept_private_and_read_again(tmp_path: Path) -> None:
    store = tmp_path / "state" / "passwords.json"
    first = DemoPasswords(store).new("demo-acme", "ana")
    other = DemoPasswords(store).new("demo-acme", "ben")

    assert (DemoPasswords(store).known("demo-acme", "ana"), DemoPasswords(store).known("demo-acme", "ben")) == (
        first,
        other,
    )
    assert first != other
    assert len(first) >= 24
    assert DemoPasswords(store).known("demo-other", "ana") is None  # a password is the realm's
    assert stat.S_IMODE(store.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("arguments", "refusal"),
    [
        (["--realm", "baton"], "the baton realm holds no people"),
        (["--server-url", "https://baton.example"], "seeds only a server on this machine"),
        # The owner role's search path has no pyfly schema, so bootstrap would stop at a missing framework table.
        (["--database-url", "postgresql+asyncpg://baton_owner:secret@127.0.0.1:1/baton"], "PYFLY_DATA_RELATIONAL_URL"),
    ],
)
def test_the_command_refuses_the_connectors_realm_and_a_remote_server(
    arguments: list[str], refusal: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    required = {
        "--server-url": "http://127.0.0.1:8080",
        "--database-url": "postgresql+asyncpg://baton_app@127.0.0.1:1/baton",
        "--keycloak-url": "http://127.0.0.1:1",
        "--keycloak-admin-password": "unused",
        "--passwords-file": str(tmp_path / "passwords.json"),
    }
    given = dict(zip(arguments[::2], arguments[1::2], strict=True))
    argv = [part for name, value in {**required, **given}.items() for part in (name, value)]
    assert main(argv) == 2
    assert refusal in capsys.readouterr().err


def test_the_accounts_of_the_realms_own_file_sign_in_with_its_password_and_are_kept(
    keycloak_server: Keycloak, tmp_path: Path
) -> None:
    """The compose stack's operator realm already holds Omar, Lea, Ana, Ben and Cara with one shared password
    (``BATON_EMULATION_PASSWORD``): the seed takes those accounts with that password and keeps it for the next run."""
    realm = keycloak_server.import_console_realm(f"demo-{secrets.token_hex(3)}", "http://127.0.0.1:9").name
    try:
        shared = secrets.token_urlsafe(18)
        lea = keycloak_server.create_person(realm, Person("lea", "Lea Park", "lea@acme.example", shared))
        passwords = DemoPasswords(tmp_path / "passwords.json")
        target = Target(ServerSettings(database_url="unused"), keycloak_server, realm, passwords, realm_password=shared)

        people = demo_accounts(target, lambda *_: None)

        assert (people["lea"].subject, people["lea"].password) == (lea.subject, shared)
        assert passwords.known(realm, "lea") == shared
        assert people["raj"].password not in (shared, "")  # an account the seed creates gets a password of its own
        assert keycloak_server.find_person(realm, "raj") == people["raj"].subject
    finally:
        keycloak_server.delete_realm(realm)


def test_an_account_whose_password_the_seed_does_not_know_stops_it(keycloak_server: Keycloak, tmp_path: Path) -> None:
    realm = keycloak_server.import_console_realm(f"demo-{secrets.token_hex(3)}", "http://127.0.0.1:9").name
    try:
        keycloak_server.create_person(realm, Person("lea", "Lea Park", "lea@acme.example"))
        target = Target(
            ServerSettings(database_url="unused"), keycloak_server, realm, DemoPasswords(tmp_path / "p.json")
        )

        with pytest.raises(RuntimeError, match="--realm-password"):
            demo_accounts(target, lambda *_: None)
    finally:
        keycloak_server.delete_realm(realm)
