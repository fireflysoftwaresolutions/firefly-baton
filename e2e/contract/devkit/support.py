"""The importer driven through the suite's ``Api``, so every call it makes is checked against the contract, and the
reads that compare what baton serves with what the fixture repository holds."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from baton_import import ImportOutcome, run_import
from e2e.harness.api import Answer, Api
from e2e.harness.paths import REPO_ROOT

FIXTURE = REPO_ROOT / "packages" / "devkit-import" / "tests" / "fixtures" / "handoff"


class ContractClient:
    """``baton_import``'s view of a client (``request(method, path, json=, idempotency_key=)``) over ``Api.call``:
    each request becomes its contract operation, and an answer the contract does not allow fails the test."""

    def __init__(self, api: Api) -> None:
        self.api = api
        self.answers: list[Answer] = []

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Answer:
        if method == "GET" and path.startswith("/v1/imports/"):
            answer = self.api.call("getImport", path={"importId": path.split("/")[3]})
        elif path == "/v1/imports":
            answer = self.api.call("createImport", body=json, idempotency_key=idempotency_key)
        elif path.endswith("/batches"):
            import_id = path.split("/")[3]
            answer = self.api.call(
                "importBatch", path={"importId": import_id}, body=json, idempotency_key=idempotency_key
            )
        elif path.endswith(":complete"):
            import_id = path.split("/")[3].removesuffix(":complete")
            answer = self.api.call("completeImport", path={"importId": import_id}, idempotency_key=idempotency_key)
        else:
            raise AssertionError(f"the importer called {method} {path}, which is not an import operation")
        self.answers.append(answer)
        answer.expect(200, 201)
        return answer


def copy_fixture(target: Path) -> Path:
    shutil.copytree(FIXTURE, target)
    return target


def import_fixture(
    api: Api, root: Path, *, dry_run: bool = False, identity_map: Mapping[str, Mapping[str, str]] | None = None
) -> ImportOutcome:
    return run_import(ContractClient(api), root, dry_run=dry_run, identity_map=identity_map)


def read(api: Api, operation_id: str, **path: str) -> dict[str, Any]:
    return api.call(operation_id, path=path).expect(200).json()


def every(api: Api, operation_id: str, *, path: Mapping[str, str] | None = None, **query: Any) -> list[dict[str, Any]]:
    """Every item of a paged list, following its cursor; ``path`` holds the operation's path parameters."""
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = (
            api.call(operation_id, path=dict(path or {}), query={**query, "cursor": cursor, "limit": 200})
            .expect(200)
            .json()
        )
        items.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return items
