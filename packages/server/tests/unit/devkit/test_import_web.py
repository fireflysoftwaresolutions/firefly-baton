"""``/v1/imports`` over HTTP on a web slice: the five operations answer the contract's ``Import``, ``ImportPage``
and ``ImportReport``, an idempotency key replays the first answer, a token without the ``import`` scope is refused,
and a forged audit record answers ``import-chain-broken``."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

import pytest
from pyfly.testing import PyFlyTestClient

from baton_server.integration.devkit.commands import (
    CompleteImportHandler,
    CreateImportHandler,
    GetImportHandler,
    ImportBatchHandler,
    ListImportsHandler,
)
from baton_server.integration.devkit.controller import ImportController
from baton_server.integration.devkit.service import ImportService
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.unit.devkit.fakes import (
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
    GetImportHandler,
    ListImportsHandler,
)
ANA = principal()
READER = replace(ANA, scopes=frozenset({Scope.READ}))
CALLERS = {"ana": ANA, "reader": READER}
OPEN = {"source_system": "devkit", "source_ref": "devkit:abc", "dry_run": False}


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
            json={"records": fixture_records()},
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
    records = [r for r in fixture_records() if r["kind"] == "audit_record"]
    records[0]["payload"]["record"]["action"] = "task.delete"
    response = web.client.post(
        f"/v1/imports/{created['id']}/batches",
        json={"records": records},
        headers=bearer("ana", **{"Idempotency-Key": "f"}),
    )
    problem = answer(response, "importBatch", 409)
    assert problem["type"].endswith("/import-chain-broken")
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


async def test_a_chain_break_in_a_file_the_contract_does_not_name_is_refused(web: Web) -> None:
    breaks = [{"file": "audit/ana@m-a1b2c3d4/2026-11/2026-11-22.jsonl", "first_bad_line": 1, "kind": "edited"}]
    response = web.client.post(
        "/v1/imports", json={**OPEN, "chain_breaks": breaks}, headers=bearer("ana", **{"Idempotency-Key": "day"})
    )
    answer(response, "createImport", 422)
