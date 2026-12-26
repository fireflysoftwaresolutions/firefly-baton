"""Which token may start an import that maps devkit identities to other members (C-MG-02, ADR 0024 as amended by
D255), through the whole server on PostgreSQL 17 with real tokens: the person's device token imports what is theirs
only, and the one-hour admin token from ``baton login --admin``, issued after a fresh sign-in, approves a map that
names another member.

The tokens carry the scopes the device flow gives them (``AGENT_SCOPES`` for a device, ``ADMIN_SCOPES`` for an
admin), so the test fails when the admin token loses the scope an import needs.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import AGENT_SCOPES, TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def start_import(application: Running, token: str, identity_map: dict[str, Any]) -> Any:  # noqa: F811 - the running server's fixture
    body = {"source_system": "devkit", "source_ref": "devkit:handoff", "dry_run": True, "identity_map": identity_map}
    async with http(token, **{"Idempotency-Key": uuid.uuid4().hex}) as client:
        return await client.post(f"{application.url}/v1/imports", json=body)


async def test_the_device_token_starts_an_import_whose_map_names_only_its_own_member(
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    device = await issue(organization, kind=TokenKind.DEVICE, scopes=AGENT_SCOPES)
    own = await start_import(application, device, {"ana@ana-mbp": {"member": encode("mbr", organization.member_id)}})
    assert own.status_code == 201, own.text


async def test_a_map_naming_another_member_is_refused_on_the_device_token_and_opened_on_the_admin_token(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> None:
    ben = await add_member(baton, organization, "Ben")
    device = await issue(organization, kind=TokenKind.DEVICE, scopes=AGENT_SCOPES)
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    others = {
        "ana@ana-mbp": {"member": encode("mbr", organization.member_id)},
        "ben@ben-xps": {"member": encode("mbr", ben.member_id)},
    }

    refused = await start_import(application, device, others)
    approved = await start_import(application, admin, others)

    assert refused.status_code == 403, refused.text
    assert refused.json()["slug"] == "recent-sign-in-required"  # Ana is an admin, never stepped up on a device token
    assert approved.status_code == 201, approved.text
    assert approved.json()["state"] == "open"
