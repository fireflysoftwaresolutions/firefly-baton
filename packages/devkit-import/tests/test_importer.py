"""The importer drives the import API: open, batches of at most 500 records in apply order, complete; each call
with an idempotency key that a retry of the same import repeats, so a retried batch applies once."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from baton_import import batches, plan_import, run_import
from baton_import.records import APPLY_ORDER, ImportRecord

REPORT = {
    "counts": {},
    "unmapped_identities": [],
    "secrets_redacted": 0,
    "chain_breaks": [],
    "older_than_retention": 0,
    "problems": [],
}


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
    api = RecordingApi()
    outcome = run_import(api, handoff, dry_run=False, identity_map={"ana@m-a1b2c3d4": {"member": "mbr_x"}})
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
    assert opened["identity_map"] == {"ana@m-a1b2c3d4": {"member": "mbr_x"}}
    sent = api.calls[2][2]["records"]
    assert len(sent) == len(plan_import(handoff).records) == 32
    assert (outcome.state, outcome.report["counts"]) == ("completed", {"item": {"created": 3}})
    assert outcome.local["chain_breaks"] == [
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}
    ]


def test_the_chain_breaks_travel_with_the_opening_of_the_import(handoff: Path) -> None:
    api = RecordingApi()
    run_import(api, handoff, dry_run=True)
    assert api.calls[0][2]["chain_breaks"] == [
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}
    ]


def test_a_break_in_a_day_file_stays_in_the_local_summary_until_the_contract_names_day_files(handoff: Path) -> None:
    day = handoff / "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.jsonl"
    day.write_text(day.read_text().replace('"action":"', '"action":"edited.', 1))
    api = RecordingApi()
    outcome = run_import(api, handoff, dry_run=True)
    assert api.calls[0][2]["chain_breaks"] == [
        {"file": "audit/ben@m-e5f6g7h8/2026-11.jsonl", "first_bad_line": 2, "kind": "edited"}
    ]
    assert {"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.jsonl", "first_bad_line": 1, "kind": "edited"} in (
        outcome.local["chain_breaks"]
    )


def test_records_go_in_apply_order_projects_first_and_audit_records_in_chain_order(handoff: Path) -> None:
    api = RecordingApi()
    run_import(api, handoff, dry_run=True)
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
