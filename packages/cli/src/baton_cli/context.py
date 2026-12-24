"""What every ``baton`` command shares: the server origin, its token, the SDK client, output and exit codes.

Exit codes (R14.4): 0 done, 2 refused or invalid, 3 conflict, 4 not found, 5 baton unreachable or failed on its
side (fail open), 6 denied because baton is unreachable or failed (fail closed), 130 stopped with Ctrl-C.
``--json`` prints the API's fields (R14.2); text is for people. A read of a past moment (``--as-of``) also says on
stderr which journal position and commit time it answered (``Baton-Journal-Position``, ``Baton-As-Of``).

Which token a command sends: the admin token for the commands that need one (``baton login --admin``); inside an
agent session (``BATON_SESSION`` names it) that session's token, so baton applies an agent's rules to what the agent
runs (R46.7); otherwise the device token, whose person-only writes wait for the person's confirmation in the
console (:mod:`baton_cli.confirm`). Commands that change people's settings, projects, milestones and teams refuse to
run inside an agent session at all.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO, cast

from baton_cli.hook.files import data_dir, read_json, write_json
from baton_cli.hook.git import Repository, resolve_repository
from baton_cli.hook.origin import environment_token, select_origin
from baton_cli.hook.secrets import admin_item, device_item, read_secret, session_item
from baton_sdk import AnswerPosition, BatonClient, BatonProblemError

DONE, INVALID, CONFLICT, NOT_FOUND, UNREACHABLE, FAIL_CLOSED = 0, 2, 3, 4, 5, 6
INTERRUPTED = 130  # 128 + SIGINT, as shells report a command stopped with Ctrl-C
NOT_SIGNED_IN = "not signed in: run baton login --url https://<your baton server>"
ADMIN_NEEDED = "this needs an admin token, which lasts one hour: run baton login --admin, then run the command again"
AGENT_MARKERS = ("BATON_SESSION", "CLAUDECODE", "CODEX_THREAD_ID")
# The detail of the server's 404 for a path no controller serves (baton_server.app._unmatched): its not-found type
# is the one a missing record has too, whose detail is "No such <record>." instead.
UNSERVED_PATH = "No such operation."
READS = frozenset({"GET", "HEAD"})
MCP_SESSIONS = "mcp-sessions.json"
"""The MCP hosts' own sessions the header helper keeps, ``{origin: {host_kind: session}}`` (packaging.md)."""


class CommandError(Exception):
    """A command cannot go on; ``code`` is its exit code and the message says what to do."""

    def __init__(self, message: str, code: int = INVALID) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Context:
    environment: dict[str, str]
    out: TextIO = field(default_factory=lambda: sys.stdout)
    err: TextIO = field(default_factory=lambda: sys.stderr)
    as_json: bool = False
    cwd: str = field(default_factory=os.getcwd)
    sleep: Callable[[float], None] | None = None
    opener: Callable[[str], object] | None = None
    no_browser: bool = False
    direct_session: str | None = None
    """The device's direct session this command used, once :meth:`session` gave it one."""
    rotation_budget: float | None = None
    """Seconds the device token's rotation may take, its wait for another process's rotation included, for a command
    the host runs within its own timeout as it runs a hook (``mcp-headers``); None gives a command's 5 s call and
    the lock's whole wait."""
    moment: AnswerPosition | None = None
    """The journal position and commit time of the latest answer to a read of a past moment this command made."""

    @property
    def data(self) -> Path:
        return data_dir(self.environment)

    def origin(self) -> str:
        selection = select_origin(self.data, self.environment)
        if selection.origin is None:
            raise CommandError(selection.warning or NOT_SIGNED_IN)
        return selection.origin

    def device_token(self) -> str:
        selection = select_origin(self.data, self.environment)
        if selection.environment_token:
            return selection.environment_token
        origin = self.origin()
        token = read_secret(device_item(origin), self.environment)
        if not token:
            raise CommandError(NOT_SIGNED_IN)
        from baton_cli.hook.rotation import rotate_if_due

        budget = self.rotation_budget
        if budget is None:
            return rotate_if_due(self.data, origin, token, self.environment, now=time.time(), budget=5.0)
        return rotate_if_due(
            self.data,
            origin,
            token,
            self.environment,
            now=time.time(),
            budget=budget,
            deadline=time.monotonic() + budget,
        )

    def client(
        self, *, authenticated: bool = True, origin: str | None = None, admin: bool = False, device: bool = False
    ) -> BatonClient:
        """``device``: the device token even inside an agent session, for what the device itself starts, such as an
        MCP host's own session."""
        target = origin or self.origin()
        token: str | None = None
        options: dict[str, Any] = {}
        if admin:
            token = read_secret(admin_item(target), self.environment)
            if not token:
                raise CommandError(ADMIN_NEEDED)
        elif authenticated:
            token = None if device else self.agent_session_token(target)
            if token is None:
                from baton_cli.confirm import waiter

                token = self.device_token()
                options["confirm"] = waiter(self)
        if self.sleep is not None:
            options["sleep"] = self.sleep
        return BatonClient(target, token, on_position=self._answered, **options)

    def _answered(self, found: AnswerPosition) -> None:
        if found.as_of is not None:
            self.moment = found

    def agent_session_token(self, origin: str) -> str | None:
        """The token of the agent session this command runs in (``BATON_SESSION``), when the device stores it."""
        session = self.environment.get("BATON_SESSION")
        if not session or environment_token(self.environment):
            return None
        return read_secret(session_item(origin, session), self.environment)

    def in_agent_session(self) -> bool:
        """Whether an agent host runs this command (a Claude Code or Codex shell, or a named baton session)."""
        return any(self.environment.get(name) for name in AGENT_MARKERS)

    def require_person(self, command: str) -> None:
        """Refuse a command that only the person may run with their own sign-in (hooks.md, "Agents")."""
        if self.in_agent_session():
            raise CommandError(
                f"{command} changes settings only a person changes, with their own sign-in: run it in your own "
                "terminal, outside the agent session"
            )

    def repository(self) -> Repository | None:
        return resolve_repository(self.cwd)

    def emit(self, data: object, text: str) -> None:
        if self.as_json:
            # Escaped when the stream cannot hold every character (a Windows code page), so the data stays exact.
            encoding = str(getattr(self.out, "encoding", None) or "utf-8").lower().replace("-", "").replace("_", "")
            whole = encoding == "utf8"
            self.out.write(json.dumps(data, indent=2, ensure_ascii=not whole, sort_keys=True) + "\n")
        elif text:
            self.out.write(text.rstrip("\n") + "\n")

    def warn(self, text: str) -> None:
        self.err.write(text.rstrip("\n") + "\n")

    # The CLI's own session (ADR 0017: direct use of the CLI opens a session with agent ``direct``) ------------

    def session(self, client: BatonClient) -> str:
        """The session CLI claims belong to: ``BATON_SESSION``, else this device's direct session for the origin."""
        named = self.environment.get("BATON_SESSION")
        if named:
            return named
        origin = client.origin
        stored = read_json(self.data / "direct-session.json") or {}
        session = stored.get(origin)
        self.direct_session = session if isinstance(session, str) else self.start_direct_session(client)
        return self.direct_session

    def start_direct_session(self, client: BatonClient) -> str:
        session = self._start_session(client, "direct", unstored="the device token stands in")
        stored = read_json(self.data / "direct-session.json") or {}
        write_json(self.data / "direct-session.json", {**stored, client.origin: session})
        return session

    def host_session(self, origin: str, host_kind: str) -> str | None:
        """The session an MCP host's header helper keeps for ``origin`` (``mcp-sessions.json``), or None."""
        session = self._host_entries(origin).get(host_kind)
        return session if isinstance(session, str) else None

    def host_sessions(self, origin: str) -> list[str]:
        """Every session the MCP hosts' header helper keeps for ``origin``, whatever the host."""
        return [session for session in self._host_entries(origin).values() if isinstance(session, str)]

    def forget_host_sessions(self, origin: str) -> None:
        """Forget the MCP hosts' sessions for ``origin``; the file goes once it names no origin."""
        path = self.data / MCP_SESSIONS
        stored = read_json(path)
        if stored is None or stored.pop(origin, None) is None:
            return
        if stored:
            write_json(path, stored)
        else:
            path.unlink(missing_ok=True)

    def _host_entries(self, origin: str) -> dict[str, object]:
        hosts = (read_json(self.data / MCP_SESSIONS) or {}).get(origin)
        return cast(dict[str, object], hosts) if isinstance(hosts, dict) else {}

    def start_host_session(self, client: BatonClient, host_kind: str) -> str:
        """Start an MCP host's own session for the header helper and keep it in ``mcp-sessions.json``, apart from the
        direct session, which stays the person's own (packaging.md, D728); the other hosts' sessions stay."""
        session = self._start_session(client, host_kind, unstored="mcp-headers prints no token")
        stored = read_json(self.data / MCP_SESSIONS) or {}
        hosts = stored.get(client.origin)
        kept = cast(dict[str, object], hosts) if isinstance(hosts, dict) else {}
        write_json(self.data / MCP_SESSIONS, {**stored, client.origin: {**kept, host_kind: session}})
        return session

    def _start_session(self, client: BatonClient, host_kind: str, *, unstored: str) -> str:
        """startSession with no hooks; its token is kept for its 12 hours, and ``unstored`` says what a store that
        failed leaves."""
        from baton_cli.credentials import CredentialStore, CredentialStoreError

        repository = self.repository()
        body: dict[str, object] = {"host_kind": host_kind, "hooks": "none", "client": {"version": version()}}
        if repository is not None and repository.remote and repository.branch:
            body["repo"] = {
                "remote": repository.remote,
                "branch": repository.branch,
                **({"head": repository.head} if repository.head else {}),
            }
        started = client.start_session(cast(Any, body))
        session = started["session"]["id"]
        secret = (started.get("session_token") or {}).get("token")
        if secret and not environment_token(self.environment):
            try:
                CredentialStore(self.environment).set(session_item(client.origin, session), secret, expires_in=43_200)
            except CredentialStoreError as error:
                self.warn(f"baton: the session token was not stored ({error}); {unstored}")
        return session

    def drop_direct_session(self) -> bool:
        """Forget the direct session this command used after the server said a session ended; False when the command
        used none (it named a session, or runs in an agent's session, ``BATON_SESSION``, whose next hook call starts
        the new one), so the ended session was another one and nothing runs again."""
        used, self.direct_session = self.direct_session, None
        if used is None or self.environment.get("BATON_SESSION"):
            return False
        try:
            origin = self.origin()
        except CommandError:
            return False
        self.forget_direct_session(origin, used)
        return True

    def forget_direct_session(self, origin: str, session: str | None = None) -> None:
        """Forget the device's direct session for ``origin``; with ``session``, only while it is still that one, so a
        session another command started in the meantime stays."""
        stored = read_json(self.data / "direct-session.json") or {}
        if session is not None and stored.get(origin) != session:
            return
        stored.pop(origin, None)
        write_json(self.data / "direct-session.json", stored)

    # Claims this device holds, with their current fencing tokens (R4.8) ---------------------------------------

    def held(self) -> dict[str, Mapping[str, object]]:
        stored = read_json(self.data / "claims.json") or {}
        return {key: cast(Mapping[str, object], value) for key, value in stored.items() if isinstance(value, dict)}

    def remember_claim(self, claim: Mapping[str, object], *, session: str | None = None) -> None:
        """Keep a claim's fencing token and resource, and the session that holds it: ``baton watch`` names that
        session for a save the claim covers (D76). A renew keeps what was known of the claim before."""
        stored = read_json(self.data / "claims.json") or {}
        claim_id = claim.get("id")
        if isinstance(claim_id, str):
            known = stored.get(claim_id)
            entry: dict[str, object] = dict(cast(dict[str, object], known)) if isinstance(known, dict) else {}
            entry.update(fencing_token=claim.get("fencing_token"), resource_key=claim.get("resource_key"))
            if session is not None:
                entry["session"] = session
            stored[claim_id] = entry
            write_json(self.data / "claims.json", stored)

    def forget_claim(self, claim_id: str) -> None:
        stored = read_json(self.data / "claims.json") or {}
        if stored.pop(claim_id, None) is not None:
            write_json(self.data / "claims.json", stored)


def server_failure(problem: BatonProblemError) -> str:
    """The line for an answer of 500 or more that the transport did not retry: the server's own failure.

    A read changed nothing. A change may have been made all the same: a proxy can answer 500 after the server
    committed, and running the command again sends a new request with a new idempotency key.
    """
    request = problem.problem.get("instance")
    named, give = (f", request {request}", "the request id") if request else ("", "the time it failed")
    if problem.method in READS:
        return (
            f"baton: the server failed on this request ({problem.status}{named}); the request changed nothing. "
            f"Run the command again; if it fails again, give your baton administrator {give}."
        )
    return (
        f"baton: the server failed on this request ({problem.status}{named}), and it may have made the change "
        f"before it failed. Check before you run the command again; if it fails again, give your baton "
        f"administrator {give}."
    )


def version() -> str:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as installed

    try:
        return installed("firefly-baton-cli")
    except PackageNotFoundError:
        return "0+unknown"
