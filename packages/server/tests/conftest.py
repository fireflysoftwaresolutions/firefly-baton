"""Shared by the server's test suites: one pytest session at a time on a PostgreSQL server.

The integration suite installs its databases on a cluster (tests/integration/conftest.py, which the MCP and web
suites reuse) whose login roles are cluster-wide, and each session gives them a password of its own. A second
session on the same server (a ``BATON_TEST_POSTGRES_URL`` that several runs share) would change the password the
first one connects with, and the first one's tests would fail with InvalidPasswordError. So a session holds an
advisory lock on the server, in its ``postgres`` database, from the moment a test first asks for the ``cluster``
fixture until the session ends; a second session that finds it held stops at once, before it changes anything, and
names the session that holds it. A session on a server of its own (Testcontainers, each CI job) takes a lock nobody
else asks for, and a session that never asks for ``cluster`` (the unit tests) takes none.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
from typing import Any

import asyncpg
import pytest

SESSION_LOCK = (0x62746E, 1)
"""``pg_try_advisory_lock(int, int)``'s key for a pytest session on the server (``0x62746E``: "btn")."""


@dataclasses.dataclass
class Held:
    """The connection that holds the lock, on an event loop of its own: test loops come and go around it."""

    loop: asyncio.AbstractEventLoop
    connection: asyncpg.Connection

    def release(self) -> None:
        if self.loop.is_closed():
            return
        if not self.connection.is_closed():
            self.connection.terminate()  # no round trip: the server may be stopping (a Testcontainers teardown)
        self.loop.close()


class SessionLock:
    """The hooks, registered as a plugin of the whole session: a conftest's own hooks see only the nodes under its
    folder, and a session-scoped fixture such as ``cluster`` is set up on the session's node."""

    def __init__(self) -> None:
        self.held: dict[tuple[str, int], Held] = {}

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(self, fixturedef: pytest.FixtureDef[Any], request: pytest.FixtureRequest) -> Any:
        cluster = yield
        if fixturedef.argname == "cluster":
            key = (cluster.host, cluster.port)
            if key not in self.held:  # the MCP suite's ``cluster`` is the same server once more
                self.held[key] = hold(cluster)
                fixturedef.addfinalizer(self.held[key].release)  # before the cluster's teardown stops the server
        return cluster

    def pytest_unconfigure(self, config: pytest.Config) -> None:
        for held in self.held.values():
            held.release()


PLUGIN = "baton-test-session-lock"


def pytest_configure(config: pytest.Config) -> None:
    if not config.pluginmanager.has_plugin(PLUGIN):
        config.pluginmanager.register(SessionLock(), PLUGIN)


def hold(cluster: Any) -> Held:
    """The session's lock on ``cluster``'s server, or ``pytest.exit`` naming the session that holds it."""
    loop = asyncio.new_event_loop()
    connection = loop.run_until_complete(
        asyncpg.connect(
            cluster.dsn("postgres"),
            server_settings={"application_name": f"baton tests, pytest pid {os.getpid()}", "idle_session_timeout": "0"},
        )
    )
    if loop.run_until_complete(connection.fetchval("SELECT pg_try_advisory_lock($1, $2)", *SESSION_LOCK)):
        return Held(loop, connection)
    holder = loop.run_until_complete(
        connection.fetchrow(
            "SELECT a.application_name, a.backend_start FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
            "WHERE l.locktype = 'advisory' AND l.granted AND l.classid = $1 AND l.objid = $2 AND l.objsubid = 2",
            *SESSION_LOCK,
        )
    )
    loop.run_until_complete(connection.close())
    loop.close()
    who = f"{holder['application_name']}, since {holder['backend_start']:%H:%M:%S}" if holder else "it just ended"
    pytest.exit(
        f"Another pytest session holds the test server {cluster.host}:{cluster.port} ({who}). Its login roles take "
        "a password per session, so this session would change the one it connects with. Wait for it to end, or give "
        "this session a server of its own: another BATON_TEST_POSTGRES_URL, or none for Testcontainers.",
        returncode=pytest.ExitCode.USAGE_ERROR,
    )
