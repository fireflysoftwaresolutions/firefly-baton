"""The running application for the MCP suite: the whole server (every bean the scan finds) on the integration
suite's PostgreSQL 17, served by Uvicorn on a loopback port, with real baton tokens.

``application`` starts once per module: ``create_application`` as ``baton-server`` builds it, on a database
installed and migrated as a deployment does (``tests/integration/conftest.py``), connected as ``baton_app``. Tests
create their own organization (``organization``) and tokens (``issue``), so they never see each other's rows.
"""

from __future__ import annotations

import contextlib
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio
from pyfly.core import PyFlyApplication

from baton_server.app import BatonApplication, configuration_path, create_application
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.ports import TokenStore
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.registry.application.api import RegistryApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import (  # noqa: F401 - fixtures of the integration suite
    Organization,
    baton,
    cluster,
    create_organization,
    database_factory,
)
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.support import free_port, serving

AGENT_SCOPES = frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.PLANS, Scope.LEDGER, Scope.HANDOFFS, Scope.INBOX})


@dataclass(frozen=True)
class Running:
    """The served application: its URL and its pyfly context (for test setup through the server's own beans)."""

    url: str
    pyfly: PyFlyApplication

    def bean[T](self, kind: type[T]) -> T:
        return self.pyfly.context.get_bean(kind)

    async def in_unit(self, org_id: uuid.UUID, member_id: uuid.UUID | None, work: Callable[[], Any]) -> Any:
        """``work`` in one unit as a command runs it: a unit that wrote state without a journal entry gets the
        fixture entry and its journal position (ADR 0036), as the integration suite's units do."""
        return await in_unit(TransactionSettings(org_id, member_id, "req-mcp-suite"), work)


@pytest.fixture(scope="module")
def port() -> int:
    return free_port()


@contextlib.contextmanager
def environment(values: dict[str, str]) -> Iterator[None]:
    """``values`` in the process environment while the server reads its configuration, then the old values."""
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def application(baton: Any, port: int) -> AsyncIterator[Running]:  # noqa: F811 - the integration suite's fixture
    """The server's configuration as a deployment gives it (the profile, the database, the public origin), read
    while the server starts; the environment is restored once it runs."""
    values = {
        "PYFLY_PROFILES_ACTIVE": "test",
        "PYFLY_DATA_RELATIONAL_URL": baton.url("baton_app", driver="asyncpg"),
        "PYFLY_BATON_PUBLIC_URL": f"http://127.0.0.1:{port}",
    }
    with environment(values):
        pyfly = PyFlyApplication(BatonApplication, config_path=configuration_path())
        served = serving(create_application(pyfly), port)
        url = await served.__aenter__()
    try:
        yield Running(url, pyfly)
    finally:
        await served.__aexit__(None, None, None)


@pytest_asyncio.fixture(loop_scope="module")
async def organization(baton: Any, application: Running) -> Organization:  # noqa: F811
    """The integration suite's minimal organization, with its repository bound to its project as a whole and this
    release's built-in item types and registry documents loaded, as a new organization's bootstrap loads them."""
    org = await create_organization(baton)
    registry = application.bean(RegistryApi)
    await application.in_unit(org.id, None, lambda: registry.load_built_ins(org.id))
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO source_bindings (org_id, id, project_id, source_id, path_prefix, prefix_range) "
            "VALUES ($1, $2, $3, $4, '', '(,)')",
            org.id,
            uuid.uuid4(),
            org.project_id,
            org.source_id,
        )
    return org


@pytest.fixture
def issue(application: Running) -> Callable[..., Any]:
    """``await issue(org, kind=TokenKind.DEVICE, scopes=…)``: a real token for the organization's member."""

    async def issued(
        org: Organization,
        *,
        kind: TokenKind = TokenKind.DEVICE,
        scopes: frozenset[Scope] = AGENT_SCOPES,
        session_id: uuid.UUID | None = None,
        member: Member | None = None,
    ) -> str:
        secret = generate_token(kind)
        member_id = member.member_id if member is not None else org.member_id
        device_id = member.device_id if member is not None else org.device_id
        holders: dict[str, Any] = {"subject_member_id": member_id, "device_id": device_id}
        if kind is TokenKind.SESSION:
            holders.update(session_id=session_id, actor_agent_id=org.agent_id)
        store = application.bean(TokenStore)
        clock = application.bean(DatabaseClock)

        async def add() -> None:
            now = await clock.now()
            token = new_token(org_id=org.id, token_id=uuid7(), secret=secret, scopes=scopes, now=now, **holders)
            await store.add(token)

        await application.in_unit(org.id, member_id, add)
        return secret.plaintext

    return issued


@dataclass(frozen=True)
class Member:
    """A second person of an organization, with a device of their own."""

    member_id: uuid.UUID
    device_id: uuid.UUID
    agent_id: uuid.UUID


async def add_member(database: Any, org: Organization, display_name: str) -> Member:
    """Another active person, their agent and a device, in ``org`` (as the integration suite creates the first)."""
    member = Member(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'member', $3, $4)",
            org.id,
            member.member_id,
            display_name,
            f"{member.member_id.hex[:8]}@{org.slug}.test",
        )
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            org.id,
            org.team_id,
            member.member_id,
        )
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', $4, 'linux')",
            org.id,
            member.device_id,
            member.member_id,
            f"{display_name.lower()}-laptop",
        )
        await connection.execute(  # Claude Code on that laptop (R46.9)
            "INSERT INTO agents (org_id, id, member_id, host_kind, device_id) VALUES ($1, $2, $3, 'claude-code', $4)",
            org.id,
            member.agent_id,
            member.member_id,
            member.device_id,
        )
    return member


@pytest.fixture
def start_session(application: Running) -> Callable[..., Any]:
    """``await start_session(token, org)``: a session started by the server's own session service for the token's
    caller, as ``session.start`` starts one; answers its id."""

    async def started(
        token: str,
        org: Organization,
        *,
        branch: str = "main",
        host_kind: str = "claude-code",
        project_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        principal = await application.bean(Authenticator).authenticate_bearer(token, "req-mcp-suite")
        sessions = application.bean(SessionService)
        request = SessionStartRequest(
            host_kind=host_kind, host_session_id=uuid.uuid4().hex, branch=branch, project_id=project_id
        )
        begun = await application.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
        return begun.session.id

    return started
