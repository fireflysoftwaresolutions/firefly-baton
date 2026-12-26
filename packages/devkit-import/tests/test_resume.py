"""A stopped import is resumed by the same command, whatever the handoff repository's commit is now (D337): the
server answers ``import-open`` for the new run's key, and the importer resumes its own import of the same source,
abandons its own stopped dry run and opens a new one, and stops with the server's answer for anyone else's."""

from __future__ import annotations

import dataclasses
import json as jsonlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from baton_import import importer, plan_import, run_import

ANA, BEN = "mbr_01jfb0q4z6x8n2m4k6h8g0f2aa", "mbr_01jfb0q4z6x8n2m4k6h8g0f2bb"
# The run is on Ana's machine: her audit trail maps to her, and Ben's is left out.
HERE = ["ana@m-a1b2c3d4"]


class ProblemError(Exception):
    """What the SDK raises for a problem answer: its status and its problem details."""

    def __init__(self, status: int, problem: dict[str, Any]) -> None:
        super().__init__(problem.get("detail"))
        self.status = status
        self.problem = problem


class Answer:
    def __init__(self, body: dict[str, Any]) -> None:
        self._body = body

    def json(self) -> dict[str, Any]:
        return self._body


def report(applied: int = 0) -> dict[str, Any]:
    return {"counts": {"item": {"created": applied}} if applied else {}, "problems": []}


class Server:
    """The import operations as the server keeps them: one open import per organization, a key replays its first
    answer (a refusal stores nothing) and refuses another body with 422, ``import-open`` names the open import, and
    only its starter or an admin sees its id and source."""

    def __init__(self, caller: str = ANA, *, admin: bool = False) -> None:
        self.caller, self.admin = caller, admin
        self.imports: dict[str, dict[str, Any]] = {}
        self.replies: dict[str, dict[str, Any]] = {}
        self.bodies: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.stop_after: int | None = None  # batches answered before the connection drops

    def open_one(self, source_ref: str, dry_run: bool, *, by: str = ANA, applied: int = 0) -> str:
        import_id = f"imp_{len(self.imports):026d}"
        self.imports[import_id] = {
            "id": import_id,
            "state": "open",
            "dry_run": dry_run,
            "source_ref": source_ref,
            "by": by,
            "report": report(applied),
            "created_at": "2026-12-22T18:02:00Z",
        }
        return import_id

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Answer:
        self.calls.append((method, path))
        if method == "GET":
            return Answer(self._body(self.imports[path.rsplit("/", 1)[1]]))
        assert idempotency_key is not None
        sent = f"{method} {path} {jsonlib.dumps(json, sort_keys=True)}"
        if self.bodies.setdefault(idempotency_key, sent) != sent:
            raise ProblemError(
                422,
                {
                    "type": "https://baton.firefly.dev/problems/idempotency-key-reuse",
                    "detail": "This idempotency key was used for another request.",
                },
            )
        if idempotency_key not in self.replies:
            try:
                self.replies[idempotency_key] = self._answer(path, json)
            except Exception:
                del self.bodies[idempotency_key]  # a refusal stores nothing
                raise
        return Answer(self.replies[idempotency_key])

    def _body(self, row: dict[str, Any]) -> dict[str, Any]:
        return {k: row[k] for k in ("id", "state", "dry_run", "report", "created_at")}

    def _answer(self, path: str, body: Any) -> dict[str, Any]:
        if path == "/v1/imports":
            open_now = next((row for row in self.imports.values() if row["state"] == "open"), None)
            if open_now is not None:
                seen = open_now["by"] == self.caller or self.admin
                raise ProblemError(
                    409,
                    {
                        "type": "https://baton.firefly.dev/problems/import-open",
                        "detail": "Ana Lima's import is open in this organization.",
                        "open_import": {
                            "id": open_now["id"] if seen else None,
                            "source_ref": open_now["source_ref"] if seen else None,
                            "dry_run": open_now["dry_run"],
                            "started_by": {"id": open_now["by"], "display_name": "Ana Lima"},
                        },
                    },
                )
            return self._body(self.imports[self.open_one(body["source_ref"], body["dry_run"], by=self.caller)])
        import_id = path.split("/")[3].split(":")[0]
        row = self.imports[import_id]
        if path.endswith(":abandon") or path.endswith(":complete"):
            row["state"] = "abandoned" if path.endswith(":abandon") else "completed"
            return self._body(row)
        if self.stop_after is not None and len(self.batches()) > self.stop_after:
            raise ConnectionError("the connection dropped")
        row["report"] = report(sum(c["item"]["created"] for c in [row["report"]["counts"]] if c) + 1)
        return row["report"]

    def batches(self) -> list[str]:
        return [path for method, path in self.calls if path.endswith("/batches")]

    def abandoned(self) -> list[str]:
        return [path.split("/")[3].removesuffix(":abandon") for _, path in self.calls if path.endswith(":abandon")]


def moved(handoff: Path) -> Any:
    """The plan as the next run reads it after devkit committed to the handoff repository."""
    return dataclasses.replace(plan_import(handoff), source_commit="b" * 40)


def test_a_run_stopped_mid_import_resumes_it_after_the_commit_moved(handoff: Path) -> None:
    server = Server()
    server.stop_after = 0
    with pytest.raises(ConnectionError):
        run_import(server, handoff, dry_run=False)
    stopped = next(iter(server.imports))
    server.imports[stopped]["report"] = report(5)  # what its earlier batches applied
    server.stop_after = None
    said: list[str] = []
    outcome = run_import(server, handoff, dry_run=False, plan=moved(handoff), progress=said.append, member=ANA)
    assert (outcome.import_id, outcome.state) == (stopped, "completed")
    assert server.abandoned() == []
    assert f"resuming {stopped} (started 2026-12-22T18:02:00Z, 5 records counted)" in said


def test_a_run_stopped_after_a_batch_resumes_after_a_real_commit_moved_head(
    committed: Path, run_git: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every record carries the HEAD commit, so the commit devkit makes between the runs changes every batch's body:
    a batch the first run applied is sent again with a new key, and the server counts its records as unchanged."""
    small = importer.batches
    monkeypatch.setattr(importer, "batches", lambda records: small(records, size=10))
    server = Server()
    server.stop_after = 1
    with pytest.raises(ConnectionError):
        run_import(server, committed, dry_run=False, member=ANA, machines=HERE)
    stopped = next(iter(server.imports))
    run_git(committed, "commit", "-q", "--allow-empty", "-m", "devkit: session line")
    server.stop_after = None
    said: list[str] = []
    outcome = run_import(server, committed, dry_run=False, progress=said.append, member=ANA, machines=HERE)
    assert (outcome.import_id, outcome.state, outcome.batches) == (stopped, "completed", 4)
    assert f"resuming {stopped} (started 2026-12-22T18:02:00Z, 1 records counted)" in said
    assert len(server.batches()) == 1 + 1 + 4  # applied, dropped, then every batch of the resumed run


def test_a_run_without_refuse_unverified_after_one_with_it_stopped_resumes_it(handoff: Path) -> None:
    server = Server()
    server.stop_after = 0
    with pytest.raises(ConnectionError):
        run_import(server, handoff, dry_run=False, refuse_unverified=True, member=ANA)
    stopped = next(iter(server.imports))
    server.stop_after = None
    outcome = run_import(server, handoff, dry_run=False, member=ANA)
    assert (outcome.import_id, outcome.state) == (stopped, "completed")


def test_a_stopped_dry_run_is_abandoned_and_a_new_one_opened(handoff: Path) -> None:
    for plan in (None, moved(handoff)):  # the same commit replays the key; a new one gets import-open
        server = Server()
        server.stop_after = 0
        with pytest.raises(ConnectionError):
            run_import(server, handoff, dry_run=True)
        stopped = next(iter(server.imports))
        server.imports[stopped]["report"] = report(3)
        server.stop_after = None
        outcome = run_import(server, handoff, dry_run=True, plan=plan)
        assert server.abandoned() == [stopped]
        assert outcome.import_id != stopped
        assert (outcome.state, server.imports[stopped]["state"]) == ("completed", "abandoned")


def test_a_stopped_dry_run_does_not_hold_up_the_import(handoff: Path) -> None:
    server = Server()
    dry = server.open_one(plan_import(handoff).source_ref, True, applied=2)
    outcome = run_import(server, handoff, dry_run=False)
    assert (server.abandoned(), server.imports[outcome.import_id]["dry_run"]) == ([dry], False)


@pytest.mark.parametrize(
    ("caller", "admin", "source", "dry_run", "member"),
    [
        (BEN, False, None, False, BEN),  # another member's import: Ben sees neither its id nor its source
        (ANA, False, "devkit:another-repository", False, ANA),  # Ana's import of another source
        (ANA, False, None, True, ANA),  # a dry run while Ana's import is open
        (BEN, True, None, False, BEN),  # an admin sees Ana's import, but it is not Ben's to resume
    ],
)
def test_an_open_import_that_is_not_this_runs_to_resume_stops_it_with_the_servers_answer(
    handoff: Path, caller: str, admin: bool, source: str | None, dry_run: bool, member: str
) -> None:
    server = Server(caller, admin=admin)
    held = server.open_one(source or plan_import(handoff).source_ref, False)
    with pytest.raises(ProblemError) as stopped:
        run_import(server, handoff, dry_run=dry_run, member=member)
    assert "Ana Lima" in str(stopped.value)
    assert (server.batches(), server.abandoned(), server.imports[held]["state"]) == ([], [], "open")


class Racing(Server):
    """An open import that ends between the refusal and the server's look at it: ``import-open`` without
    ``open_import``, ``times`` times."""

    def __init__(self, times: int) -> None:
        super().__init__()
        self.times = times

    def _answer(self, path: str, body: Any) -> dict[str, Any]:
        if path == "/v1/imports" and self.times:
            self.times -= 1
            raise ProblemError(409, {"type": "https://baton.firefly.dev/problems/import-open"})
        return super()._answer(path, body)


def test_an_import_that_ended_meanwhile_is_tried_again_once(handoff: Path) -> None:
    assert run_import(Racing(1), handoff, dry_run=False).state == "completed"
    endless = Racing(5)
    with pytest.raises(ProblemError):
        run_import(endless, handoff, dry_run=False)
    assert endless.times == 3


class MappedServer(Server):
    """The server after updateImport: each import answers its identity map and version, and a ``PATCH`` replaces
    the map at the version read."""

    def __init__(self) -> None:
        super().__init__()
        self.patches: list[Any] = []

    def _body(self, row: dict[str, Any]) -> dict[str, Any]:
        return {**super()._body(row), "identity_map": row.get("identity_map", {}), "version": row.get("version", 1)}

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Answer:
        if method != "PATCH":
            return super().request(method, path, json=json, idempotency_key=idempotency_key)
        self.calls.append((method, path))
        row = self.imports[path.rsplit("/", 1)[1]]
        assert isinstance(json, dict)
        sent = cast("dict[str, Any]", json)
        assert sent["base_version"] == row.get("version", 1)
        self.patches.append(sent)
        row.update(identity_map=sent["identity_map"], version=row.get("version", 1) + 1)
        return Answer(self._body(row))


ERASED = {"former member 1": {"member": BEN}}
"""What the erasure sweep leaves of Ben's machine in an open import's map: his identity renamed, his member kept."""


def test_a_resumed_import_whose_map_an_erasure_renamed_keeps_the_renamed_entry(handoff: Path) -> None:
    """An erasure renames an identity of the open import's map to ``former member <n>``, which no devkit run maps:
    the resumed run sends that entry back unchanged with its own, and sends nothing when it adds none."""
    server = MappedServer()
    server.stop_after = 0
    with pytest.raises(ConnectionError):
        run_import(server, handoff, dry_run=False, member=ANA, machines=HERE)
    stopped = next(iter(server.imports))
    server.imports[stopped].update(identity_map={**ERASED, HERE[0]: {"member": ANA}}, version=2)
    server.stop_after = None

    same = run_import(server, handoff, dry_run=False, plan=moved(handoff), member=ANA, machines=HERE)
    assert (same.import_id, same.state, server.patches) == (stopped, "completed", [])

    server.imports[stopped]["state"] = "open"
    found = {"ana@m-new": {"member": ANA}}
    run_import(server, handoff, dry_run=False, plan=moved(handoff), identity_map=found, member=ANA, machines=HERE)
    assert server.patches == [
        {"identity_map": {**ERASED, HERE[0]: {"member": ANA}, "ana@m-new": {"member": ANA}}, "base_version": 2}
    ]
