"""``/v1/imports`` over HTTP on a web slice: the five operations answer the contract's ``Import``, ``ImportPage``
and ``ImportReport``, an idempotency key replays the first answer, a token without the ``import`` scope is refused,
and a forged audit record answers ``import-chain-broken``."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from pyfly.testing import PyFlyTestClient

from baton_protocol.ids import encode
from baton_server.integration.devkit import models
from baton_server.integration.devkit.commands import (
    AbandonImportHandler,
    CompleteImportHandler,
    CreateImportHandler,
    GetImportHandler,
    ImportBatchHandler,
    ListImportsHandler,
    UpdateImportHandler,
)
from baton_server.integration.devkit.controller import ImportController
from baton_server.integration.devkit.service import AUDIT_FILE, ImportService
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.unit.devkit.fakes import (
    BEN_ID,
    MemoryImports,
    RecordingJournal,
    RecordingTargets,
    fixture_records,
    principal,
    provider,
)
from packages.server.tests.unit.devkit.test_import_service import ANA_ID
from packages.server.tests.unit.shared.clock import FixedClock
from packages.server.tests.web.support import answer, bearer, web_client

BEANS = (
    ImportController,
    CreateImportHandler,
    ImportBatchHandler,
    CompleteImportHandler,
    AbandonImportHandler,
    GetImportHandler,
    ListImportsHandler,
    UpdateImportHandler,
)
ANA = principal()
READER = replace(ANA, scopes=frozenset({Scope.READ}))
BEN = principal(BEN_ID)
CALLERS = {"ana": ANA, "reader": READER, "ben": BEN}
# Ana imports her own history: she maps her machine to herself, and sends her machine's audit trail only.
OPEN = {
    "source_system": "devkit",
    "source_ref": "devkit:abc",
    "dry_run": False,
    "identity_map": {"ana@m-a1b2c3d4": {"member": encode("mbr", ANA_ID)}},
}
CONTRACT = Path(__file__).resolve().parents[5] / "contracts" / "openapi.yaml"
BENS_MONTH = "audit/ben@m-e5f6g7h8/2026-11.jsonl"


def anas_records() -> list[dict[str, Any]]:
    return [r for r in fixture_records() if r["source_file"] != BENS_MONTH]


@dataclass
class Web:
    client: PyFlyTestClient
    store: MemoryImports
    targets: RecordingTargets


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    store, targets = MemoryImports(), RecordingTargets({"ana@m-a1b2c3d4": ANA_ID})
    service = ImportService(store, provider(targets), RecordingJournal(), FixedClock())
    async with web_client(*BEANS, callers=CALLERS, overrides={ImportService: service}) as client:
        yield Web(client, store, targets)


def opened(web: Web, key: str = "open-1") -> dict[str, object]:
    return answer(
        web.client.post("/v1/imports", json=OPEN, headers=bearer("ana", **{"Idempotency-Key": key})),
        "createImport",
        201,
    )


async def test_an_import_opens_takes_its_batches_and_completes_with_its_report(web: Web) -> None:
    created = opened(web)
    assert (created["state"], created["dry_run"], created["source_system"]) == ("open", False, "devkit")
    path = f"/v1/imports/{created['id']}"
    report = answer(
        web.client.post(
            f"{path}/batches",
            json={"records": anas_records()},
            headers=bearer("ana", **{"Idempotency-Key": "batch-1"}),
        ),
        "importBatch",
        200,
    )
    assert report["counts"]["item"]["created"] == 4
    done = answer(
        web.client.post(f"{path}:complete", headers=bearer("ana", **{"Idempotency-Key": "done-1"})),
        "completeImport",
        200,
    )
    assert done["state"] == "completed"
    assert done["completed_at"] is not None
    read = answer(web.client.get(path, headers=bearer("ana")), "getImport", 200)
    assert read["report"]["counts"]["item"]["created"] == 4
    page = answer(web.client.get("/v1/imports", headers=bearer("ana")), "listImports", 200)
    assert [item["id"] for item in page["items"]] == [created["id"]]


async def test_a_replayed_batch_answers_the_first_report_and_applies_nothing_again(web: Web) -> None:
    created = opened(web)
    url = f"/v1/imports/{created['id']}/batches"
    body = {"records": fixture_records()[:5]}
    first = web.client.post(url, json=body, headers=bearer("ana", **{"Idempotency-Key": "b"}))
    assert first.status_code == 200
    calls = len(web.targets.calls)
    again = web.client.post(url, json=body, headers=bearer("ana", **{"Idempotency-Key": "b"}))
    assert again.headers["idempotency-replayed"] == "true"
    assert again.json() == first.json()
    assert len(web.targets.calls) == calls


async def test_a_token_without_the_import_scope_is_refused(web: Web) -> None:
    response = web.client.post("/v1/imports", json=OPEN, headers=bearer("reader", **{"Idempotency-Key": "r"}))
    answer(response, "createImport", 403)


async def test_a_forged_audit_record_answers_import_chain_broken(web: Web) -> None:
    created = opened(web)
    records = [r for r in anas_records() if r["kind"] == "audit_record"]
    records[0]["payload"]["record"]["action"] = "task.delete"
    response = web.client.post(
        f"/v1/imports/{created['id']}/batches",
        json={"records": records},
        headers=bearer("ana", **{"Idempotency-Key": "f"}),
    )
    problem = answer(response, "importBatch", 409)
    assert problem["type"].endswith("/import-chain-broken")
    assert "does not match its hash" in problem["detail"]
    assert web.store.records == {}


async def test_an_audit_trail_of_a_machine_the_identity_map_leaves_out_answers_import_chain_broken(web: Web) -> None:
    created = opened(web)
    records = [r for r in fixture_records() if r["source_file"] == BENS_MONTH]
    response = web.client.post(
        f"/v1/imports/{created['id']}/batches",
        json={"records": records},
        headers=bearer("ana", **{"Idempotency-Key": "m"}),
    )
    problem = answer(response, "importBatch", 409)
    assert problem["type"].endswith("/import-chain-broken")
    assert (problem["source_id"], problem["chain"], problem["position"]) == (
        records[0]["source_id"],
        "ben@m-e5f6g7h8/2026-11",
        1,
    )
    assert "the machine it comes from is not in the identity map" in problem["detail"]
    assert web.store.records == {}


async def test_a_batch_over_500_records_is_refused_by_the_contract(web: Web) -> None:
    created = opened(web)
    record = fixture_records()[0]
    response = web.client.post(
        f"/v1/imports/{created['id']}/batches",
        json={"records": [record] * 501},
        headers=bearer("ana", **{"Idempotency-Key": "big"}),
    )
    answer(response, "importBatch", 422)


async def test_chain_breaks_sent_with_the_import_are_its_report_s_and_hold_its_batches(web: Web) -> None:
    month = "audit/ana@m-a1b2c3d4/2026-11.jsonl"
    breaks = [{"file": month, "first_bad_line": 3, "kind": "unlinked"}]
    created = answer(
        web.client.post(
            "/v1/imports", json={**OPEN, "chain_breaks": breaks}, headers=bearer("ana", **{"Idempotency-Key": "cb"})
        ),
        "createImport",
        201,
    )
    assert created["report"]["chain_breaks"] == breaks
    audit = [r for r in fixture_records() if r["source_file"] == month]
    response = web.client.post(
        f"/v1/imports/{created['id']}/batches",
        json={"records": audit},
        headers=bearer("ana", **{"Idempotency-Key": "cb-1"}),
    )
    problem = answer(response, "importBatch", 409)
    assert problem["type"].endswith("/import-chain-broken")
    assert (problem["file"], problem["first_bad_line"]) == (month, 3)


async def test_a_day_file_or_held_day_chain_break_opens_the_import(web: Web) -> None:
    breaks = [
        {"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-21.held.json", "first_bad_line": 0, "kind": "unreadable"},
        {"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.jsonl", "first_bad_line": 1, "kind": "edited"},
    ]
    response = web.client.post(
        "/v1/imports", json={**OPEN, "chain_breaks": breaks}, headers=bearer("ana", **{"Idempotency-Key": "day"})
    )
    assert answer(response, "createImport", 201)["report"]["chain_breaks"] == breaks


async def test_a_chain_break_in_a_file_the_contract_does_not_name_is_refused(web: Web) -> None:
    breaks = [{"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.json", "first_bad_line": 1, "kind": "edited"}]
    response = web.client.post(
        "/v1/imports", json={**OPEN, "chain_breaks": breaks}, headers=bearer("ana", **{"Idempotency-Key": "bad"})
    )
    answer(response, "createImport", 422)


async def test_an_open_import_answers_import_open_naming_who_started_it(web: Web) -> None:
    created = opened(web)
    mine = web.client.post("/v1/imports", json=OPEN, headers=bearer("ana", **{"Idempotency-Key": "open-2"}))
    bens = {**OPEN, "identity_map": {}}
    theirs = web.client.post("/v1/imports", json=bens, headers=bearer("ben", **{"Idempotency-Key": "open-3"}))
    own, other = answer(mine, "createImport", 409), answer(theirs, "createImport", 409)
    assert own["type"].endswith("/import-open")
    assert (own["open_import"]["id"], own["open_import"]["source_ref"]) == (created["id"], "devkit:abc")
    assert (other["open_import"]["id"], other["open_import"]["started_by"]["display_name"]) == (None, "Ana Lima")


async def test_an_abandoned_import_answers_its_report_and_makes_room_for_another(web: Web) -> None:
    created = opened(web)
    path = f"/v1/imports/{created['id']}:abandon"
    assert web.client.post(path, headers=bearer("ben", **{"Idempotency-Key": "ab-0"})).status_code == 404
    ended = answer(web.client.post(path, headers=bearer("ana", **{"Idempotency-Key": "ab-1"})), "abandonImport", 200)
    assert (ended["state"], ended["report"]["unverified_audit_records"]) == ("abandoned", 0)
    replay = web.client.post(path, headers=bearer("ana", **{"Idempotency-Key": "ab-1"}))
    assert (replay.headers["idempotency-replayed"], replay.json()) == ("true", ended)
    again = web.client.post(path, headers=bearer("ana", **{"Idempotency-Key": "ab-2"}))
    assert answer(again, "abandonImport", 409)["type"].endswith("/transition-not-allowed")
    assert opened(web, "open-again")["state"] == "open"


async def test_an_open_import_changes_its_map_at_the_version_it_read_and_answers_its_etag(web: Web) -> None:
    """AC-517, AC-521 (R32.20): updateImport takes the map at the version it read and answers the new ETag."""
    created = opened(web)
    assert (created["identity_map"], created["version"]) == (OPEN["identity_map"], 1)
    path = f"/v1/imports/{created['id']}"
    ana = encode("mbr", ANA_ID)
    new = {"ana@m-a1b2c3d4": {"member": ana, "device_name": "work laptop"}, "ana@m-new": {"member": ana}}
    headers = bearer("ana", **{"Idempotency-Key": "map-1", "If-Match": '"1"'})
    response = web.client.patch(path, json={"identity_map": new}, headers=headers)
    changed = answer(response, "updateImport", 200)
    assert (changed["identity_map"], changed["version"], response.headers["etag"]) == (new, 2, '"2"')
    replay = web.client.patch(path, json={"identity_map": new}, headers=headers)
    assert (replay.headers["idempotency-replayed"], replay.json()) == ("true", changed)
    stale = web.client.patch(
        path, json={"identity_map": {}, "base_version": 1}, headers=bearer("ana", **{"Idempotency-Key": "map-2"})
    )
    problem = answer(stale, "updateImport", 412)
    assert (problem["type"].endswith("/stale-version"), problem["current"]["version"]) == (True, 2)
    unversioned = web.client.patch(path, json={"identity_map": {}}, headers=bearer("ana", **{"Idempotency-Key": "m3"}))
    assert answer(unversioned, "updateImport", 428)["type"].endswith("/precondition-required")
    assert answer(web.client.get(path, headers=bearer("ana")), "getImport", 200)["identity_map"] == new


@pytest.mark.parametrize(
    "entry",
    [
        {"member": "ana"},  # not a member id
        {"member": encode("mbr", ANA_ID), "device": "laptop"},  # a field the contract does not have
        {"member": encode("mbr", ANA_ID), "device_name": "x" * 201},  # a device name past 200 characters
        {"member": encode("mbr", ANA_ID), "device_name": None},  # a device name that is not a string
    ],
)
async def test_a_map_entry_the_contract_does_not_allow_is_refused(web: Web, entry: dict[str, str]) -> None:
    created = opened(web)
    response = web.client.patch(
        f"/v1/imports/{created['id']}",
        json={"identity_map": {"ana@m-a1b2c3d4": entry}, "base_version": 1},
        headers=bearer("ana", **{"Idempotency-Key": "bad-map"}),
    )
    answer(response, "updateImport", 422)


async def test_a_map_past_2000_identities_is_refused(web: Web) -> None:
    created = opened(web)
    ana = {"member": encode("mbr", ANA_ID)}
    response = web.client.patch(
        f"/v1/imports/{created['id']}",
        json={"identity_map": {f"ana@m-{n}": ana for n in range(2001)}, "base_version": 1},
        headers=bearer("ana", **{"Idempotency-Key": "huge"}),
    )
    answer(response, "updateImport", 422)


async def test_another_member_cannot_see_or_change_an_import_s_map(web: Web) -> None:
    """AC-520 (R32.20): another member's change answers 404."""
    created = opened(web)
    response = web.client.patch(
        f"/v1/imports/{created['id']}",
        json={"identity_map": {}, "base_version": 1},
        headers=bearer("ben", **{"Idempotency-Key": "bens"}),
    )
    answer(response, "updateImport", 404)


def test_the_body_and_the_service_check_chain_break_files_with_the_contracts_one_pattern() -> None:
    schema = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]["ImportCreate"]
    pattern = schema["properties"]["chain_breaks"]["items"]["properties"]["file"]["pattern"]
    assert (models.AUDIT_FILE, AUDIT_FILE.pattern) == (pattern, pattern)
