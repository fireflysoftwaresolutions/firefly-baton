"""An open import stops at the first batch after a member its identity map names is deactivated, through the whole
server on PostgreSQL 17. The batch answers 422 validation at the identity's map entry, applies nothing, and says how
many records the import's earlier batches applied, which stay; the import stays open, so it can be remapped, the
member reactivated, or the import abandoned.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from baton_protocol.ids import encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_import_attribution import ImportClient, ImportProblem
from packages.server.tests.integration.test_import_chain_heads import call, imported, month, wire
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.unit.devkit.fakes import MACHINE, chain_lines

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(loop_scope="module")
async def admin(
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> ImportClient:
    token = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    return ImportClient(application.url, token)


@pytest.mark.parametrize("dry_run", [False, True], ids=["import", "dry run"])
async def test_a_batch_after_a_mapped_member_is_deactivated_stops_at_the_map_entry_and_applies_nothing(
    baton: Any,
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
    tmp_path: Path,
    dry_run: bool,
) -> None:
    ana = await add_member(baton, organization, "Ana")
    records = wire(month(tmp_path, chain_lines(5)))
    body = {
        "source_system": "devkit",
        "source_ref": "fp:former",
        "dry_run": dry_run,
        "identity_map": {MACHINE: {"member": encode("mbr", ana.member_id)}},
    }
    import_id = (await call(admin, "POST", "/v1/imports", body, key="open:former"))["id"]
    first = await call(admin, "POST", f"/v1/imports/{import_id}/batches", {"records": records[:3]}, key="batch:1")
    assert first["counts"]["audit_record"]["created"] == 3
    before = await imported(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE members SET status = 'deactivated', deactivated_at = now() WHERE org_id = $1 AND id = $2",
            organization.id,
            ana.member_id,
        )

    with pytest.raises(ImportProblem) as refused:
        await call(admin, "POST", f"/v1/imports/{import_id}/batches", {"records": records[3:]}, key="batch:2")

    problem = refused.value.problem
    assert (refused.value.status, problem["type"].rsplit("/", 1)[-1]) == (422, "validation")
    assert problem["errors"] == [{"pointer": f"/identity_map/{MACHINE}", "message": "former member"}]
    assert "3 records" in problem["detail"]
    assert await imported(baton, organization) == before  # the refused batch journaled nothing
    still = await call(admin, "GET", f"/v1/imports/{import_id}")
    assert (still["state"], still["report"]["counts"]["audit_record"]["created"]) == ("open", 3)
