"""The session cache: what the CLI remembers about one host session between hook processes (hooks.md, "Local state").

``sessions/<host>-<host session id>.json`` in the data directory, user-only, no tokens: the baton session id or the
local key used while baton was unreachable, the last client sequence number, the cached policy, the claims and
fencing tokens held, the ``tool_use_id`` dedupe set, the repository facts and git's answer of whether it ignores each
edited path (10 seconds each), the queued warn text and the heartbeat's process id. Changes go through
:meth:`SessionCache.update` under a lock, so that concurrent hooks of one session (parallel tool calls) never reuse a
sequence number.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar, cast

from baton_cli.hook.files import FileLock, read_json, write_json
from baton_cli.hook.git import Repository
from baton_protocol.hooks import HeldToken, PathEntry
from baton_protocol.paths import PathRuleError, parse_pattern, path_key

T = TypeVar("T")
REPOSITORY_SECONDS = 10.0
DEDUPE_SECONDS = 60.0
KEEP_AFTER_END_SECONDS = 24 * 3600.0
_SAFE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")

Data = dict[str, object]


def cache_path(data_dir: Path, host: str, host_session_id: str) -> Path:
    if _SAFE.match(host_session_id):
        return data_dir / "sessions" / f"{host}-{host_session_id}.json"
    import hashlib  # only for a host session id that is not a safe file name

    name = hashlib.sha256(host_session_id.encode()).hexdigest()
    return data_dir / "sessions" / f"{host}-{name}.json"


class SessionCache:
    def __init__(self, path: Path, data: Data) -> None:
        self.path = path
        self.data = data

    @classmethod
    def open(cls, data_dir: Path, host: str, host_session_id: str) -> SessionCache:
        path = cache_path(data_dir, host, host_session_id)
        return cls(path, read_json(path) or {"host": host, "host_session_id": host_session_id})

    def update(self, change: Callable[[Data], T]) -> T:
        """Re-read the file under its lock, apply ``change`` and write it back; return what ``change`` returned."""
        with FileLock(self.path.with_suffix(".lock")):
            current = read_json(self.path) or dict(self.data)
            result = change(current)
            write_json(self.path, current)
            self.data = current
            return result

    # Reads -------------------------------------------------------------------------------------------------

    def text(self, key: str) -> str | None:
        value = self.data.get(key)
        return value if isinstance(value, str) and value else None

    @property
    def session(self) -> str | None:
        return self.text("session")

    @property
    def policy(self) -> dict[str, object] | None:
        value = self.data.get("policy")
        return cast(dict[str, object], value) if isinstance(value, dict) else None

    def repository(self, now: float) -> Repository | bool | None:
        """The cached repository when fresh: a Repository, None (no repository), or False (not cached)."""
        cached = self.data.get("repo")
        if not isinstance(cached, dict):
            return False
        fields = cast(dict[str, object], cached)
        at = fields.get("at")
        if not isinstance(at, int | float) or now - float(at) > REPOSITORY_SECONDS:
            return False
        root = fields.get("root")
        if not isinstance(root, str):
            return None

        def optional(key: str) -> str | None:
            value = fields.get(key)
            return value if isinstance(value, str) else None

        return Repository(
            root=root,
            remote=optional("remote"),
            branch=optional("branch"),
            head=optional("head"),
            case_insensitive=fields.get("case_insensitive") is True,
            prefix=optional("prefix"),
        )

    def ignore_answers(self, keys: list[str], now: float) -> tuple[set[str], list[str]]:
        """Of ``keys``, those git ignores by its answers of the last 10 seconds, and those to ask git about."""
        table = self.data.get("ignore")
        answers = cast(dict[str, object], table) if isinstance(table, dict) else {}
        ignored: set[str] = set()
        unknown: list[str] = []
        for key in keys:
            answer = answers.get(key)
            pair = (
                cast(list[object], answer) if isinstance(answer, list) and len(cast(list[object], answer)) == 2 else []
            )
            at, value = (pair[0], pair[1]) if pair else (None, None)
            if isinstance(at, int | float) and now - float(at) <= REPOSITORY_SECONDS and isinstance(value, bool):
                if value:
                    ignored.add(key)
            else:
                unknown.append(key)
        return ignored, unknown

    def seen(self, tool_use_id: str, now: float) -> str | None:
        """The stdout already printed for this ``tool_use_id`` in the last 60 seconds (Windows fires twice)."""
        table = self.data.get("dedupe")
        entry = cast(dict[str, object], table).get(tool_use_id) if isinstance(table, dict) else None
        if not isinstance(entry, dict):
            return None
        fields = cast(dict[str, object], entry)
        at, stdout = fields.get("at"), fields.get("stdout")
        if isinstance(at, int | float) and now - float(at) <= DEDUPE_SECONDS and isinstance(stdout, str):
            return stdout
        return None

    def held_tokens(self, paths: tuple[PathEntry, ...], *, case_insensitive: bool) -> tuple[HeldToken, ...]:
        """The claims and fencing tokens this session holds for these paths (R4.9)."""
        held = self.data.get("held")
        if not isinstance(held, list):
            return ()

        def fold(text: str) -> str:
            return text.casefold() if case_insensitive else text

        wanted = {fold(entry.path) for entry in paths}
        tokens: dict[str, HeldToken] = {}
        for item in cast(list[object], held):
            if not isinstance(item, dict):
                continue
            fields = cast(dict[str, object], item)
            path, claim, fencing = fields.get("path"), fields.get("claim"), fields.get("fencing_token")
            if not isinstance(claim, str) or not isinstance(fencing, int):
                continue
            patterns = fields.get("patterns")
            exact = isinstance(path, str) and fold(path) in wanted
            covered = isinstance(patterns, list) and _covers(cast(list[object], patterns), paths, case_insensitive)
            if exact or covered:
                tokens[claim] = HeldToken(claim=claim, fencing_token=fencing)
        return tuple(tokens.values())


def _covers(patterns: list[object], paths: tuple[PathEntry, ...], case_insensitive: bool) -> bool:
    """Whether a claim's path patterns cover one of ``paths`` (a pattern that no longer parses covers nothing)."""
    for written in patterns:
        if not isinstance(written, str):
            continue
        try:
            pattern = parse_pattern(written, case_sensitive=not case_insensitive)
        except PathRuleError:
            continue
        if any(pattern.covers_path(path_key(entry.path, case_sensitive=not case_insensitive)) for entry in paths):
            return True
    return False


# Changes, applied inside SessionCache.update -------------------------------------------------------------------


def next_sequence(data: Data) -> tuple[int, str]:
    """Assign the next client sequence number and the key prefix of its idempotency key."""
    seq = data.get("seq")
    number = (seq if isinstance(seq, int) else 0) + 1
    data["seq"] = number
    session = data.get("session")
    if isinstance(session, str) and session:
        return number, session
    local = data.get("local_key")
    if not isinstance(local, str) or not local:
        import secrets  # once per session that starts while baton is unreachable

        local = f"local-{secrets.token_hex(8)}"
        data["local_key"] = local
    return number, local


def remember_repository(data: Data, repository: Repository | None, now: float) -> None:
    if repository is None:
        data["repo"] = {"at": now, "root": None}
        return
    data["repo"] = {
        "at": now,
        "root": repository.root,
        "remote": repository.remote,
        "branch": repository.branch,
        "head": repository.head,
        "case_insensitive": repository.case_insensitive,
        "prefix": repository.prefix,
    }


def remember_ignored(data: Data, answers: dict[str, bool], now: float) -> None:
    """Keep git's answer for each path for 10 seconds; older answers go."""
    table = data.get("ignore")
    kept: dict[str, object] = {}
    for key, answer in (cast(dict[str, object], table) if isinstance(table, dict) else {}).items():
        at = cast(list[object], answer)[0] if isinstance(answer, list) and answer else None
        if isinstance(at, int | float) and now - float(at) <= REPOSITORY_SECONDS:
            kept[key] = answer
    kept.update({key: [now, value] for key, value in answers.items()})
    data["ignore"] = kept


def remember_output(data: Data, tool_use_id: str, stdout: str, now: float) -> None:
    table = data.get("dedupe")
    entries: dict[str, object] = dict(cast(dict[str, object], table)) if isinstance(table, dict) else {}
    for key, entry in list(entries.items()):
        at = cast(dict[str, object], entry).get("at") if isinstance(entry, dict) else None
        if not isinstance(at, int | float) or now - float(at) > DEDUPE_SECONDS:
            del entries[key]
    entries[tool_use_id] = {"at": now, "stdout": stdout}
    data["dedupe"] = entries


def adopt_claims(data: Data, claims: object) -> None:
    """Keep the claims a session adopted (parked from an accepted handoff, D65) with their new tokens and patterns,
    so the session's next edits under them present the tokens (R4.9). Only path claims cover edits."""
    if not isinstance(claims, list):
        return
    held = data.get("held")
    kept: list[object] = list(cast(list[object], held)) if isinstance(held, list) else []
    for item in cast(list[object], claims):
        if not isinstance(item, dict):
            continue
        claim = cast(dict[str, object], item)
        resource = claim.get("resource")
        fields = cast(dict[str, object], resource) if isinstance(resource, dict) else {}
        if fields.get("kind") != "path" or not isinstance(claim.get("fencing_token"), int):
            continue
        kept = [
            old
            for old in kept
            if not (isinstance(old, dict) and cast(dict[str, object], old).get("claim") == claim.get("id"))
        ]
        kept.append(
            {
                "claim": claim.get("id"),
                "fencing_token": claim.get("fencing_token"),
                "mode": claim.get("mode"),
                "patterns": fields.get("patterns"),
            }
        )
    data["held"] = kept


def apply_answer(data: Data, answer: dict[str, object]) -> None:
    """Keep what a ``HookAnswer`` changes locally: granted and lost claims, the policy, coordination."""
    held = data.get("held")
    claims: list[object] = list(cast(list[object], held)) if isinstance(held, list) else []
    lost = answer.get("lost")
    if isinstance(lost, list):
        gone = {
            cast(dict[str, object], item).get("claim") for item in cast(list[object], lost) if isinstance(item, dict)
        }
        claims = [
            item
            for item in claims
            if not (isinstance(item, dict) and cast(dict[str, object], item).get("claim") in gone)
        ]
    granted = answer.get("granted")
    if isinstance(granted, list):
        for item in cast(list[object], granted):
            if isinstance(item, dict):
                fields = cast(dict[str, object], item)
                claims = [
                    old
                    for old in claims
                    if not (isinstance(old, dict) and cast(dict[str, object], old).get("claim") == fields.get("claim"))
                ]
                claims.append({key: fields.get(key) for key in ("path", "claim", "fencing_token", "mode")})
    data["held"] = claims
    policy = answer.get("policy")
    if isinstance(policy, dict):
        data["policy"] = policy
    coordinated = answer.get("coordinated")
    if isinstance(coordinated, bool):
        data["coordinated"] = coordinated
