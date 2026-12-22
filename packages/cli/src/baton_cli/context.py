"""What every ``baton`` command shares: the server origin, its token, the SDK client, output and exit codes.

Exit codes (R14.4): 0 done, 2 refused or invalid, 3 conflict, 4 not found, 5 baton unreachable or failed on its
side (fail open), 6 denied because baton is unreachable or failed (fail closed). ``--json`` prints the API's fields
(R14.2); text is for people.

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
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO, cast

from baton_cli.hook.files import data_dir, read_json, write_json
from baton_cli.hook.git import Repository, resolve_repository
from baton_cli.hook.origin import select_origin
from baton_cli.hook.secrets import admin_item, device_item, read_secret, session_item
from baton_sdk import BatonClient, BatonProblemError

DONE, INVALID, CONFLICT, NOT_FOUND, UNREACHABLE, FAIL_CLOSED = 0, 2, 3, 4, 5, 6
NOT_SIGNED_IN = "not signed in: run baton login --url https://<your baton server>"
ADMIN_NEEDED = "this needs an admin token, which lasts one hour: run baton login --admin, then run the command again"
AGENT_MARKERS = ("BATON_SESSION", "CLAUDECODE", "CODEX_THREAD_ID")
READS = frozenset({"GET", "HEAD"})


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
        token = read_secret(device_item(self.origin()), self.environment)
        if not token:
            raise CommandError(NOT_SIGNED_IN)
        return token

    def client(self, *, authenticated: bool = True, origin: str | None = None, admin: bool = False) -> BatonClient:
        target = origin or self.origin()
        token: str | None = None
        options: dict[str, Any] = {}
        if admin:
            token = read_secret(admin_item(target), self.environment)
            if not token:
                raise CommandError(ADMIN_NEEDED)
        elif authenticated:
            token = self.agent_session_token(target)
            if token is None:
                from baton_cli.confirm import waiter

                token = self.device_token()
                options["confirm"] = waiter(self)
        if self.sleep is not None:
            options["sleep"] = self.sleep
        return BatonClient(target, token, **options)

    def agent_session_token(self, origin: str) -> str | None:
        """The token of the agent session this command runs in (``BATON_SESSION``), when the device stores it."""
        session = self.environment.get("BATON_SESSION")
        if not session or self.environment.get("BATON_TOKEN"):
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
        if isinstance(session, str):
            return session
        return self.start_direct_session(client)

    def start_direct_session(self, client: BatonClient) -> str:
        from baton_cli.credentials import CredentialStore, CredentialStoreError

        repository = self.repository()
        body: dict[str, object] = {"host_kind": "direct", "hooks": "none", "client": {"version": version()}}
        if repository is not None and repository.remote and repository.branch:
            body["repo"] = {
                "remote": repository.remote,
                "branch": repository.branch,
                **({"head": repository.head} if repository.head else {}),
            }
        started = client.start_session(cast(Any, body))
        session = started["session"]["id"]
        secret = (started.get("session_token") or {}).get("token")
        if secret and not self.environment.get("BATON_TOKEN"):
            try:
                CredentialStore(self.environment).set(session_item(client.origin, session), secret, expires_in=43_200)
            except CredentialStoreError as error:
                self.warn(f"baton: the session token was not stored ({error}); the device token stands in")
        stored = read_json(self.data / "direct-session.json") or {}
        write_json(self.data / "direct-session.json", {**stored, client.origin: session})
        return session

    def forget_direct_session(self, origin: str) -> None:
        stored = read_json(self.data / "direct-session.json") or {}
        stored.pop(origin, None)
        write_json(self.data / "direct-session.json", stored)

    # Claims this device holds, with their current fencing tokens (R4.8) ---------------------------------------

    def held(self) -> dict[str, Mapping[str, object]]:
        stored = read_json(self.data / "claims.json") or {}
        return {key: cast(Mapping[str, object], value) for key, value in stored.items() if isinstance(value, dict)}

    def remember_claim(self, claim: Mapping[str, object]) -> None:
        stored = read_json(self.data / "claims.json") or {}
        claim_id = claim.get("id")
        if isinstance(claim_id, str):
            stored[claim_id] = {"fencing_token": claim.get("fencing_token"), "resource_key": claim.get("resource_key")}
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
