"""An erasure leaves the erased member's ``user@machine`` nowhere in their imports' stored reports, on PostgreSQL: not
in the file of a chain break their audit trail reported (``audit/<user@machine>/…``), not in a problem line that
names their chain and machine, and not in the private state that keeps their chain names (``<user@machine>/<month>``)
as keys and values. The pseudonym takes its place, so the report still says where the break was."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_protocol.ids import encode
from baton_server.integration.devkit.service import ImportService
from baton_server.journal.adapters.persistence import JournalRepository
from baton_server.privacy.adapters.persistence.sweep import SqlErasureSweep
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.imports import SqlImports
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.unit.devkit.fakes import (
    MACHINE,
    Person,
    RecordingJournal,
    RecordingTargets,
    audit_records,
    line,
    principal,
    provider,
    v2,
)
from packages.server.tests.unit.shared.clock import FixedClock

imports = SqlImports()
MONTH = f"audit/{MACHINE}/2026-11.jsonl"
GONE = "former member 1"


@pytest.fixture
async def store(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(
        baton, SqlImports, SqlErasureSweep, JournalRepository, PostgresDatabaseClock, pool_size=4
    ) as context:
        yield context


async def test_an_erasure_leaves_the_identity_nowhere_in_the_stored_import_report(
    store: ApplicationContext, organization: Any, tmp_path: Path
) -> None:
    member = encode("mbr", organization.member_id)
    own = TransactionSettings(organization.id, organization.member_id, "import")
    # The first record names another machine as its actor, which gives the report a problem line about the chain;
    # line 3 of the month broke, which the importer reported when it opened the import.
    first = v2(1, "", actor={"user": "ben", "host": "m-e5f6g7h8"})
    records = audit_records(tmp_path, {MONTH: [line(first), line(v2(2, first["hash"]))]})
    targets = RecordingTargets()
    targets.people[organization.member_id] = Person("Ana Lima")
    service = ImportService(imports, provider(targets), RecordingJournal(), FixedClock())
    ana = dataclasses.replace(principal(organization.member_id), org_id=organization.id)
    job = await in_unit(
        own,
        lambda: service.create(
            ana,
            source_ref="r",
            source_commit=None,
            dry_run=False,
            identity_map={MACHINE: {"member": member}},
            chain_breaks=[{"file": MONTH, "first_bad_line": 3, "kind": "edited"}],
        ),
    )
    await in_unit(own, lambda: service.batch(ana, job.id, records))
    before = await in_unit(own, lambda: imports.get(organization.id, job.id))
    assert before is not None
    assert MACHINE in json.dumps(before.report["problems"])
    assert f"{MACHINE}/2026-11" in json.dumps(before.report["_state"])

    sweep = store.get_bean(SqlErasureSweep)
    erasure = TransactionSettings(organization.id, None, "erasure-sweep")
    await in_unit(erasure, lambda: sweep.sweep(organization.id, organization.member_id, GONE))

    erased = await in_unit(own, lambda: imports.get(organization.id, job.id))
    assert erased is not None
    assert MACHINE not in json.dumps({"map": erased.identity_map, "report": erased.report})
    assert erased.report["chain_breaks"][0]["file"] == f"audit/{GONE}/2026-11.jsonl"
    assert f"the chain {GONE}/2026-11" in erased.report["problems"][0]["message"]
