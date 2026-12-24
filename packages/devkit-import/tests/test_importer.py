"""The importer drives the import API: open, batches of at most 500 records in apply order, complete; each call
with an idempotency key that a retry of the same import repeats, so a retried batch applies once."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path
from typing import Any

import pytest

from baton_import import batches, importer, plan_import, run_import
from baton_import.audit import ChainBreak
from baton_import.records import APPLY_ORDER, ImportRecord

REPORT = {
    "counts": {},
    "unmapped_identities": [],
    "secrets_redacted": 0,
    "chain_breaks": [],
    "older_than_retention": 0,
    "problems": [],
}
ANA_MACHINE, BEN_MACHINE = "ana@m-a1b2c3d4", "ben@m-e5f6g7h8"
# An admin's map, which names both machines of the fixture repository: every audit trail is sent.
BOTH = {ANA_MACHINE: {"member": "mbr_x"}, BEN_MACHINE: {"member": "mbr_y"}}


class Answer:
    def __init__(self, body: dict[str, Any]) -> None:
        self._body = body

    def json(self) -> dict[str, Any]:
        return self._body


class RecordingApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any, str | None]] = []

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Answer:
        self.calls.append((method, path, json, idempotency_key))
        if method == "GET":
            return Answer({"id": "imp_01jfb0q4z6x8n2m4k6h8g0f2d4", "state": "open", "report": REPORT})
        if path == "/v1/imports":
            return Answer({"id": "imp_01jfb0q4z6x8n2m4k6h8g0f2d4", "state": "open", "report": REPORT})
        if path.endswith(":complete"):
            return Answer(
                {
                    "id": "imp_01jfb0q4z6x8n2m4k6h8g0f2d4",
                    "state": "completed",
                    "report": {**REPORT, "counts": {"item": {"created": 3}}},
                }
            )
        return Answer(REPORT)


def test_an_import_opens_sends_every_record_once_and_completes(handoff: Path) -> None:
    """AC-118: the import's report names the first break of the edited audit file, by file and line."""
    api = RecordingApi()
    outcome = run_import(api, handoff, dry_run=False, identity_map=BOTH)
    paths = [call[1] for call in api.calls]
    assert paths == [
        "/v1/imports",
        "/v1/imports/imp_01jfb0q4z6x8n2m4k6h8g0f2d4",
        "/v1/imports/imp_01jfb0q4z6x8n2m4k6h8g0f2d4/batches",
        "/v1/imports/imp_01jfb0q4z6x8n2m4k6h8g0f2d4:complete",
    ]
    opened = api.calls[0][2]
    assert opened["source_system"] == "devkit"
    assert opened["dry_run"] is False
    assert opened["identity_map"] == BOTH
    sent = api.calls[2][2]["records"]
    assert len(sent) == len(plan_import(handoff).records) == 32
    assert (outcome.state, outcome.report["counts"]) == ("completed", {"item": {"created": 3}})
    assert outcome.local["chain_breaks"] == [
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}
    ]


def test_the_chain_breaks_travel_with_the_opening_of_the_import(handoff: Path) -> None:
    api = RecordingApi()
    run_import(api, handoff, dry_run=True, identity_map=BOTH)
    assert api.calls[0][2]["chain_breaks"] == [
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}
    ]


def test_a_break_in_a_day_file_travels_with_the_opening_of_the_import(handoff: Path) -> None:
    day = handoff / "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.jsonl"
    day.write_text(day.read_text().replace('"action":"', '"action":"edited.', 1))
    api = RecordingApi()
    outcome = run_import(api, handoff, dry_run=True, identity_map=BOTH)
    breaks = [
        {"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.jsonl", "first_bad_line": 1, "kind": "edited"},
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"},
    ]
    assert api.calls[0][2]["chain_breaks"] == outcome.local["chain_breaks"] == breaks


def test_a_held_day_that_cannot_be_read_travels_with_the_opening_of_the_import(handoff: Path) -> None:
    (handoff / "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.json").write_text("{not json")
    api = RecordingApi()
    run_import(api, handoff, dry_run=True, identity_map=BOTH)
    held = {"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.json", "first_bad_line": 0, "kind": "unreadable"}
    assert held in api.calls[0][2]["chain_breaks"]
    sent = [r for call in api.calls if isinstance(call[2], dict) and "records" in call[2] for r in call[2]["records"]]
    assert not [r for r in sent if r["source_file"].endswith("2026-11-22.jsonl")]


def test_records_go_in_apply_order_projects_first_and_audit_records_in_chain_order(handoff: Path) -> None:
    api = RecordingApi()
    run_import(api, handoff, dry_run=True, identity_map=BOTH)
    sent = api.calls[2][2]["records"]
    order = [APPLY_ORDER[r["kind"]] for r in sent]
    assert order == sorted(order)
    assert sent[0]["kind"] == "project"
    audit = [(r["payload"]["chain"], r["payload"]["position"]) for r in sent if r["kind"] == "audit_record"]
    assert audit == sorted(audit)


def test_a_second_run_sends_the_same_idempotency_keys(handoff: Path) -> None:
    first, second = RecordingApi(), RecordingApi()
    run_import(first, handoff, dry_run=True)
    run_import(second, handoff, dry_run=True)
    assert [c[3] for c in first.calls] == [c[3] for c in second.calls]
    assert len({c[3] for c in first.calls if c[0] == "POST"}) == 3


def test_a_dry_run_is_asked_of_the_server_as_one(handoff: Path) -> None:
    api = RecordingApi()
    outcome = run_import(api, handoff, dry_run=True)
    assert api.calls[0][2]["dry_run"] is True
    assert outcome.dry_run is True


def _record(n: int, size: int = 10) -> ImportRecord:
    return ImportRecord("operation", f"operation:{n:04d}", 1, "log/2026-11.md", {"text": "x" * size})


class IdempotentApi:
    """The import API as the server keeps it: a repeated idempotency key replays its first answer, and an import
    is open until it is completed."""

    def __init__(self) -> None:
        self.replies: dict[str, dict[str, Any]] = {}
        self.states: dict[str, str] = {}
        self.batches: list[str] = []

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Answer:
        if method == "GET":
            import_id = path.rsplit("/", 1)[1]
            return Answer({"id": import_id, "state": self.states[import_id], "report": REPORT})
        assert idempotency_key is not None
        if idempotency_key not in self.replies:
            self.replies[idempotency_key] = self._answer(path)
        return Answer(self.replies[idempotency_key])

    def _answer(self, path: str) -> dict[str, Any]:
        if path == "/v1/imports":
            import_id = f"imp_{len(self.states):026d}"
            self.states[import_id] = "open"
            return {"id": import_id, "state": "open", "report": REPORT}
        import_id = path.split("/")[3].removesuffix(":complete")
        if path.endswith(":complete"):
            self.states[import_id] = "completed"
            return {"id": import_id, "state": "completed", "report": REPORT}
        self.batches.append(import_id)
        return REPORT


def test_a_second_import_of_a_completed_one_is_a_new_import_not_its_replay(handoff: Path) -> None:
    api = IdempotentApi()
    first = run_import(api, handoff, dry_run=False)
    second = run_import(api, handoff, dry_run=False)
    third = run_import(api, handoff, dry_run=False)
    assert len({first.import_id, second.import_id, third.import_id}) == 3
    assert api.batches == [first.import_id, second.import_id, third.import_id]
    assert (first.state, second.state, third.state) == ("completed", "completed", "completed")


def test_an_import_that_stopped_before_it_completed_resumes_on_the_next_run(handoff: Path) -> None:
    api = IdempotentApi()
    interrupted = run_import(api, handoff, dry_run=False)
    api.states[interrupted.import_id] = "open"  # as if the run stopped before its last call
    resumed = run_import(api, handoff, dry_run=False)
    assert resumed.import_id == interrupted.import_id


def test_batches_hold_at_most_500_records() -> None:
    groups = batches([_record(n) for n in range(1201)])
    assert [len(g) for g in groups] == [500, 500, 201]


def test_batches_stop_short_of_the_byte_limit() -> None:
    groups = batches([_record(n, 400) for n in range(10)], max_bytes=1500)
    assert all(sum(len(repr(r.wire())) for r in g) <= 1500 for g in groups)
    assert sum(len(g) for g in groups) == 10
    assert len(groups) > 1


CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.yaml"


def test_the_audit_file_pattern_is_the_contracts() -> None:
    yaml = pytest.importorskip("yaml")
    schema = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]["ImportCreate"]
    assert schema["properties"]["chain_breaks"]["items"]["properties"]["file"]["pattern"] == importer.AUDIT_FILE


def test_chain_breaks_the_import_cannot_carry_are_reported_not_dropped(handoff: Path) -> None:
    plan = plan_import(handoff)
    many = [
        ChainBreak(f"audit/ana@m-a1b2c3d4/2026-11/2026-11-{n % 28 + 1:02d}.jsonl", n, "edited", "") for n in range(2003)
    ]
    unnamed = ChainBreak("audit/ana@m-a1b2c3d4/2026-11/notes.jsonl", 1, "edited", "")
    plan = dataclasses.replace(plan, chain_breaks=(*many, unnamed))
    said: list[str] = []
    api = RecordingApi()
    outcome = run_import(api, handoff, dry_run=True, identity_map=BOTH, plan=plan, progress=said.append)
    assert len(api.calls[0][2]["chain_breaks"]) == 2000
    not_sent = outcome.local["chain_breaks_not_sent"]
    assert [b["first_bad_line"] for b in not_sent] == [2000, 2001, 2002, 1]
    assert not_sent[-1]["file"] == unnamed.file
    assert any(line.startswith("4 chain breaks are not sent") for line in said)


def test_an_import_that_refuses_unverified_records_says_so_when_it_opens(handoff: Path) -> None:
    api = RecordingApi()
    run_import(api, handoff, dry_run=True, refuse_unverified=True)
    assert api.calls[0][2]["refuse_unverified"] is True
    plain = RecordingApi()
    run_import(plain, handoff, dry_run=True)
    assert "refuse_unverified" not in plain.calls[0][2]


# Audit trails: the server imports a machine's trail only for the member the identity map names for that machine, and
# refuses the whole batch otherwise, so the importer sends only those trails and reports each one it leaves out.


def _sent(api: RecordingApi) -> list[dict[str, Any]]:
    return [r for call in api.calls if isinstance(call[2], dict) and "records" in call[2] for r in call[2]["records"]]


def _machines(records: list[dict[str, Any]]) -> list[str]:
    return sorted({r["payload"]["chain"].split("/")[0] for r in records if r["kind"] == "audit_record"})


def test_a_shared_repository_sends_only_the_audit_trails_the_map_names_and_reports_each_other_one(
    handoff: Path,
) -> None:
    api = RecordingApi()
    said: list[str] = []
    outcome = run_import(
        api, handoff, dry_run=True, identity_map={ANA_MACHINE: {"member": "mbr_x"}}, progress=said.append
    )
    sent = _sent(api)
    assert _machines(sent) == [ANA_MACHINE]
    assert len(sent) == len(plan_import(handoff).records) - 1  # Ben's one record before his chain's break
    assert outcome.local["audit_trails_not_sent"] == [{"machine": BEN_MACHINE, "records": 1}]
    assert f"the audit trail of {BEN_MACHINE} is not sent (1 record)" in "\n".join(said)


def test_the_break_of_an_audit_trail_that_is_not_sent_stays_in_the_local_report_only(handoff: Path) -> None:
    api = RecordingApi()
    outcome = run_import(api, handoff, dry_run=True, identity_map={ANA_MACHINE: {"member": "mbr_x"}})
    assert "chain_breaks" not in api.calls[0][2]
    assert outcome.local["chain_breaks"] == [
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}
    ]


def test_an_import_that_maps_another_members_machine_sends_that_trail(handoff: Path) -> None:
    api = RecordingApi()
    outcome = run_import(
        api,
        handoff,
        dry_run=True,
        identity_map={BEN_MACHINE: {"member": "mbr_ben"}},
        member="mbr_admin",
        machines=["omar@m-o0m0a0r0"],
    )
    assert _machines(_sent(api)) == [BEN_MACHINE]
    assert outcome.local["audit_trails_not_sent"] == [{"machine": ANA_MACHINE, "records": 5}]


def test_every_name_devkit_gave_the_local_machine_maps_to_the_member_running_the_import(handoff: Path) -> None:
    # Months written before devkit's machine id sit in a folder named after the hostname the machine carried then.
    shutil.copytree(handoff / "audit" / ANA_MACHINE, handoff / "audit" / "ana@mac-158")
    api = RecordingApi()
    run_import(api, handoff, dry_run=True, member="mbr_ana", machines=[ANA_MACHINE, "ana@mac-158"])
    assert api.calls[0][2]["identity_map"] == {ANA_MACHINE: {"member": "mbr_ana"}, "ana@mac-158": {"member": "mbr_ana"}}
    assert _machines(_sent(api)) == [ANA_MACHINE, "ana@mac-158"]


def test_a_mapping_the_caller_gives_for_the_local_machine_is_kept(handoff: Path) -> None:
    api = RecordingApi()
    given = {ANA_MACHINE: {"member": "mbr_ana", "device_name": "ana-mbp"}}
    run_import(api, handoff, dry_run=True, identity_map=given, member="mbr_ana", machines=[ANA_MACHINE])
    assert api.calls[0][2]["identity_map"] == given


def test_a_local_machine_the_repository_does_not_hold_is_not_added_to_the_map(handoff: Path) -> None:
    api = RecordingApi()
    run_import(api, handoff, dry_run=True, member="mbr_omar", machines=["omar@m-o0m0a0r0"])
    assert api.calls[0][2]["identity_map"] == {}
    assert _machines(_sent(api)) == []


def _devkit_home(home: Path, record: str, config: str | None = None, at: str = ".config/devkit/config.json") -> Path:
    state = home / ".local/state/devkit/machine.json"
    state.parent.mkdir(parents=True)
    state.write_text(record, encoding="utf-8")
    if config is not None:
        (home / at).parent.mkdir(parents=True)
        (home / at).write_text(config, encoding="utf-8")
    return home / at


# devkit's machine record: its id, and the hostnames the machine carried ("localhost" is never one of them).
RECORD = '{"id": "m-a1b2c3d4", "aliases": {"mac-158": [[0, 1]], "ana-mbp": [[1, 2]], "localhost": [[2, 3]]}}'


@pytest.mark.parametrize(
    ("config", "at", "user"),
    [
        ('{"github_user": "ana"}', ".config/devkit/config.json", "ana"),
        ('{"github_user": "ana"}', "elsewhere/devkit.json", "ana"),  # named by DEVKIT_CONFIG
        (None, ".config/devkit/config.json", "ana-local"),  # no github_user: $USER, as devkit falls back
    ],
    ids=["default-config", "DEVKIT_CONFIG", "USER"],
)
def test_the_local_machines_are_devkits_machine_id_and_the_hostnames_it_carried(
    tmp_path: Path, config: str | None, at: str, user: str
) -> None:
    path = _devkit_home(tmp_path, RECORD, config, at)
    environ = {"USER": "ana-local", **({"DEVKIT_CONFIG": str(path)} if at.startswith("elsewhere") else {})}
    assert importer.local_machines(home=tmp_path, environ=environ) == [
        f"{user}@m-a1b2c3d4",
        f"{user}@ana-mbp",
        f"{user}@mac-158",
    ]


def test_without_a_machine_record_devkit_accepts_no_machine_is_local(tmp_path: Path) -> None:
    _devkit_home(tmp_path, '{"id": "Ana-MBP", "aliases": {"ana-mbp": [[0, 1]]}}', '{"github_user": "ana"}')
    assert importer.local_machines(home=tmp_path, environ={"USER": "ana"}) == []


def _broken_at_its_first_record(handoff: Path) -> str:
    """A machine folder whose month breaks at its first record: devkit's check leaves it a break and no record."""
    folder = handoff / "audit" / "cara@m-c0c0c0c0"
    folder.mkdir()
    month = (handoff / "audit" / BEN_MACHINE / "2026-11.jsonl").read_text().splitlines(keepends=True)
    (folder / "2026-11.jsonl").write_text("".join([month[0].replace('"action":"', '"action":"edited.', 1), *month[1:]]))
    return folder.name


def test_a_local_trail_broken_at_its_first_record_is_mapped_so_its_break_is_sent(handoff: Path) -> None:
    cara = _broken_at_its_first_record(handoff)
    api = RecordingApi()
    run_import(api, handoff, dry_run=True, member="mbr_cara", machines=[cara])
    assert api.calls[0][2]["identity_map"] == {cara: {"member": "mbr_cara"}}
    assert {"file": f"audit/{cara}/2026-11.jsonl", "first_bad_line": 1, "kind": "edited"} in api.calls[0][2][
        "chain_breaks"
    ]


def test_a_trail_broken_at_its_first_record_that_is_not_sent_is_reported_with_no_records(handoff: Path) -> None:
    cara = _broken_at_its_first_record(handoff)
    outcome = run_import(RecordingApi(), handoff, dry_run=True, identity_map={ANA_MACHINE: {"member": "mbr_x"}})
    assert outcome.local["audit_trails_not_sent"] == [
        {"machine": BEN_MACHINE, "records": 1},
        {"machine": cara, "records": 0},
    ]
