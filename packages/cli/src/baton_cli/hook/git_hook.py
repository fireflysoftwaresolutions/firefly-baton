"""``baton git-hook pre-commit|pre-push|post-commit``: the backstop that catches what editors without hooks miss (R13).

- **pre-commit** sends the staged paths (both sides of renames, deletions) as ``commit.intent``; in an enforce
  project a foreign exclusive claim stops the commit (exit 1, the server's text on stderr), in advise it warns.
- **pre-push** sends the paths of every commit the remote lacks as ``push.intent``, in batches of 10,000 paths within
  15 seconds; past the budget the remainder gets the fail policy and the count is printed (EC-16). Every batch names
  those commits, so baton records the ones no hook recorded; a push of commits that change no path sends one batch.
- **post-commit** records the commit (``commit.done``: sha, parents, the author email's SHA-256) and never blocks.

An unbound repository makes the hook exit at once (R2.4). baton unreachable: the cached policy decides (fail open
by default, with a warning). ``git commit --no-verify`` bypasses local hooks and baton cannot stop it (R13.7).

In a cloud whose setup script started the task's session (:mod:`baton_cli.hook.cloud`), the hooks send that
session's token and name the session; once its token is refused, they send ``BATON_TOKEN`` (contracts/hooks.md
"Cloud sessions").
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast

from baton_cli.hook import cloud
from baton_cli.hook.cache import SessionCache, cache_path
from baton_cli.hook.debug import debug
from baton_cli.hook.files import data_dir, read_json, write_json
from baton_cli.hook.git import Repository, resolve_repository
from baton_cli.hook.origin import select_origin
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.policy import FAIL_OPEN_TEXT
from baton_cli.hook.secrets import device_item, read_secret
from baton_cli.hook.transport import Response, Unreachable, call
from baton_protocol.hooks import PathEntry
from baton_protocol.paths import PathRuleError, Pattern, parse_pattern, path_key

PUSH_BATCH = 10_000
COMMIT_BUDGET = 5.0
PUSH_BUDGET = 15.0
BATCH_BUDGET = 1.5
FALLBACK_LEAST = 0.25
"""The least of a batch's budget that sends it again with ``BATON_TOKEN`` after the cloud session's token was refused:
with less, a call that cannot answer in time would count as an outage, so the batch's paths stay unchecked."""
EVENTS = {"pre-commit": "commit.intent", "pre-push": "push.intent", "post-commit": "commit.done"}
_OBJECT = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_ZERO = re.compile(r"^0+$")

Path_ = dict[str, str]


def main(arguments: list[str]) -> int:
    """Entry of ``baton git-hook <event> [git's arguments]``."""
    if not arguments or arguments[0] not in EVENTS:
        sys.stderr.write("usage: baton git-hook pre-commit|pre-push|post-commit\n")
        return 0
    stdin = sys.stdin.read() if arguments[0] == "pre-push" else ""
    try:
        return run(arguments[0], arguments[1:], os.environ, cwd=os.getcwd(), stdin=stdin)
    except Exception as error:  # an internal failure never blocks a commit
        debug(os.environ, f"git hook failed: {type(error).__name__}: {error}")
        return 0


def run(hook: str, arguments: list[str], environment: Mapping[str, str], *, cwd: str, stdin: str = "") -> int:
    repository = resolve_repository(cwd)
    if repository is None or repository.remote is None or repository.branch is None:
        return 0
    data = data_dir(environment)
    state = RepositoryState(data, repository)
    if state.coordinated is False:
        return 0
    if hook == "pre-commit":
        paths = _staged(repository.root)
        return _check(hook, repository, environment, state, paths, commits=None, remote_ref=None)
    if hook == "post-commit":
        _record_commit(repository, environment, state)
        return 0
    del arguments  # git passes the remote name and URL; the refs come on stdin
    worst = 0
    for remote_ref, local, remote in _push_refs(stdin):
        commits = _missing_commits(repository.root, local, remote)
        paths = _commit_paths(repository.root, commits)
        worst = max(worst, _check(hook, repository, environment, state, paths, commits=commits, remote_ref=remote_ref))
    return worst


def _check(
    hook: str,
    repository: Repository,
    environment: Mapping[str, str],
    state: RepositoryState,
    paths: list[Path_],
    *,
    commits: list[str] | None,
    remote_ref: str | None,
) -> int:
    if not paths and not commits:
        return 0
    # A push whose commits change no path still names them in one batch (contracts/hooks.md "Pushed commits").
    batches = [paths[start : start + PUSH_BATCH] for start in range(0, len(paths), PUSH_BATCH)] or [[]]
    deadline = time.monotonic() + (PUSH_BUDGET if hook == "pre-push" else COMMIT_BUDGET)
    attempt = uuid.uuid4().hex
    denied: list[str] = []
    warned: list[str] = []
    unchecked: list[Path_] = []
    for index, batch in enumerate(batches):
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            unchecked.extend(path for rest in batches[index:] for path in rest)
            break
        event = _event(hook, repository, environment, batch, index, len(batches), attempt)
        if commits is not None:
            event["push"] = {"remote_ref": remote_ref or "", "commits": commits[:PUSH_BATCH]}
        answer = _send(environment, event, min(BATCH_BUDGET, remaining), Path(data_dir(environment)))
        if answer is None:
            unchecked.extend(batch)
            continue
        state.learn(answer)
        if answer.get("coordinated") is False:
            return 0
        text = answer.get("text")
        if answer.get("decision") == "deny" and isinstance(text, str):
            denied.append(text)
        elif isinstance(text, str) and text:
            warned.append(text)
    for text in [*denied, *warned]:
        sys.stderr.write(text + "\n")
    if unchecked:
        blocked = offline_denial(state.policy, unchecked, project=repository.remote)
        if blocked is not None:
            sys.stderr.write(blocked + "\n")
            return 1
        if len(unchecked) < len(paths):
            sys.stderr.write(f"baton: {len(unchecked)} paths were not checked within the time budget\n")
        elif hook == "pre-push":
            sys.stderr.write(f"baton: {len(unchecked)} paths were not checked\n")
        origin = select_origin(Path(data_dir(environment)), environment).origin
        if origin and OutageWindow(Path(data_dir(environment)), origin).warn_due(now=time.time()):
            sys.stderr.write(FAIL_OPEN_TEXT + "\n")
    return 1 if denied else 0


def _record_commit(repository: Repository, environment: Mapping[str, str], state: RepositoryState) -> None:
    head = repository.head
    if head is None:
        return
    paths = _commit_paths(repository.root, [head])
    parents = _git(repository.root, "rev-parse", f"{head}^@").split()
    email = _git(repository.root, "log", "-1", "--format=%ae", head).strip().lower()
    event = _event("post-commit", repository, environment, paths[:PUSH_BATCH], 0, 1, uuid.uuid4().hex)
    commit: dict[str, object] = {"sha": head, "parents": parents}
    if email:
        # Input only (G-3): the server maps it to a member and discards it; an empty email names nobody.
        commit["author_email_sha256"] = hashlib.sha256(email.encode()).hexdigest()
    event["commit"] = commit
    answer = _send(environment, event, BATCH_BUDGET, Path(data_dir(environment)))
    if answer is not None:
        state.learn(answer)


def _event(
    hook: str,
    repository: Repository,
    environment: Mapping[str, str],
    paths: list[Path_],
    index: int,
    count: int,
    attempt: str,
) -> dict[str, object]:
    hint = _session_hint(environment)
    held = _held_tokens(environment, hint, paths, repository)
    return {
        "v": 1,
        "event": EVENTS[hook],
        "repo": {
            "remote": repository.remote,
            "branch": repository.branch,
            **({"head": repository.head} if repository.head else {}),
        },
        "session_hint": hint,
        "paths": paths,
        "held_tokens": held,
        "commit": None,
        "batch": {"index": index, "count": count},
        "client": {
            "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "idempotency_key": f"git:{attempt}:{index}",
        },
    }


def _send(
    environment: Mapping[str, str], event: dict[str, object], budget: float, data: Path
) -> dict[str, object] | None:
    selection = select_origin(data, environment)
    if selection.origin is None:
        if selection.warning:
            sys.stderr.write(selection.warning + "\n")
        return None
    origin = selection.origin
    token = selection.environment_token or read_secret(device_item(origin), environment)
    if not token:
        return None
    window = OutageWindow(data, origin)
    if window.state(now=time.time()) == "skip":
        return None
    tokens = [token]
    kept = cloud.kept(data, origin) if selection.environment_token else None
    if kept is not None and cast(dict[str, object], event["session_hint"]).get("session") == kept.session:
        tokens.insert(0, kept.token)  # the cloud session's own token first; BATON_TOKEN once it is refused
    deadline = time.monotonic() + budget
    response: Response | None = None
    for index, sending in enumerate(tokens):
        try:
            response = call(
                "POST",
                origin,
                "/v1/git-events",
                token=sending,
                environment=environment,
                body=event,
                idempotency_key=cast(dict[str, str], event["client"])["idempotency_key"],
                budget=max(deadline - time.monotonic(), 0.0),
            )
        except Unreachable as error:
            if error.outage and not error.slow:  # a slow batch leaves the server reachable for the next one (EC-16)
                window.failed(now=time.time())
            return None
        window.recovered()
        if index == len(tokens) - 1 or not _session_over(response.status, response.json()):
            break
        if deadline - time.monotonic() < FALLBACK_LEAST:
            return None
    if response is None:
        return None
    answer = response.json()
    if response.status != 200 or not isinstance(answer, dict):
        debug(environment, f"git event answered {response.status}")
        return None
    return cast(dict[str, object], answer)


def _session_over(status: int, problem: object) -> bool:
    """Whether a refusal says the kept cloud session is over: its token expired or was revoked (401), or the session
    ended (409 ``session-ended``)."""
    kind = cast(dict[str, object], problem).get("type") if isinstance(problem, dict) else None
    return status == 401 or (status == 409 and isinstance(kind, str) and kind.endswith("/session-ended"))


def _session_hint(environment: Mapping[str, str]) -> dict[str, object]:
    """The session the agent host's environment names, if any (R13.4), else in a cloud the session its setup script
    started (:mod:`baton_cli.hook.cloud`); the server checks it belongs to us."""
    host_kind: str | None = None
    host_session: str | None = None
    if environment.get("CODEX_THREAD_ID"):
        host_kind, host_session = "codex", environment["CODEX_THREAD_ID"]
    elif environment.get("CLAUDECODE") == "1":
        host_kind = "claude-code"
        host_session = environment.get("CLAUDE_CODE_SESSION_ID") or None
    session = environment.get("BATON_SESSION") or None
    if session is None and host_kind and host_session:
        cached = read_json(cache_path(data_dir(environment), host_kind, host_session)) or {}
        found = cached.get("session")
        session = found if isinstance(found, str) else None
    if session is None:
        data = Path(data_dir(environment))
        selection = select_origin(data, environment)
        kept = cloud.kept(data, selection.origin) if selection.environment_token and selection.origin else None
        if kept is not None:
            return {"session": kept.session, "host_kind": kept.host_kind, "host_session_id": host_session}
    return {"session": session, "host_kind": host_kind, "host_session_id": host_session}


def _held_tokens(
    environment: Mapping[str, str], hint: dict[str, object], paths: list[Path_], repository: Repository
) -> list[dict[str, object]]:
    """The tokens the hinted session holds for these paths: only from the host session's cache when that cache is
    the session the hint names, so a hint set by ``BATON_SESSION`` never presents another session's tokens."""
    host_kind, host_session = hint.get("host_kind"), hint.get("host_session_id")
    if not isinstance(host_kind, str) or not isinstance(host_session, str):
        return []
    cache = SessionCache.open(data_dir(environment), host_kind, host_session)
    if cache.session is None or cache.session != hint.get("session"):
        return []
    entries = tuple(PathEntry(path=path["path"], op="modify") for path in paths)
    return [token.to_json() for token in cache.held_tokens(entries, case_insensitive=repository.case_insensitive)]


def offline_denial(policy: dict[str, object] | None, paths: list[Path_], *, project: str | None) -> str | None:
    """The fail-closed text when the cached policy fails closed and an unchecked path needs a claim."""
    if not policy or policy.get("fail") != "closed":
        return None
    kinds = policy.get("kinds_needing_claims")
    if not isinstance(kinds, list) or "path" not in kinds:
        return None
    sensitive = policy.get("path_case") == "sensitive"
    exempt: list[Pattern] = []
    for text in cast(list[object], policy.get("exempt_paths") or []):
        if isinstance(text, str):
            try:
                exempt.append(parse_pattern(text, case_sensitive=sensitive))
            except PathRuleError:
                continue
    for entry in paths:
        key = path_key(entry["path"], case_sensitive=sensitive)
        if not any(pattern.covers_path(key) for pattern in exempt):
            contact = policy.get("fail_closed_contact")
            admin = contact if isinstance(contact, str) else "your baton administrator"
            return (
                f"baton is unreachable and {project or 'this project'} requires a claim; "
                f"commits are paused. Ask an admin: {admin}"
            )
    return None


class RepositoryState:
    """What the last answer said about this repository: coordinated or not, and its policy (for offline)."""

    def __init__(self, data: Path, repository: Repository) -> None:
        name = hashlib.sha256(f"{repository.remote}\n{repository.root}".encode()).hexdigest()[:32]
        self._data = data
        self._root = repository.root
        self._path = data / "repos" / f"{name}.json"
        self._stored = read_json(self._path) or {}

    @property
    def coordinated(self) -> bool | None:
        value = self._stored.get("coordinated")
        return value if isinstance(value, bool) else None

    @property
    def policy(self) -> dict[str, object] | None:
        """The policy of the last answer for this repository, else of a hook session in this checkout."""
        value = self._stored.get("policy")
        if isinstance(value, dict):
            return cast(dict[str, object], value)
        for path in sorted((self._data / "sessions").glob("*.json")):
            cached = read_json(path) or {}
            repo, policy = cached.get("repo"), cached.get("policy")
            if (
                isinstance(repo, dict)
                and cast(dict[str, object], repo).get("root") == self._root
                and isinstance(policy, dict)
            ):
                return cast(dict[str, object], policy)
        return None

    def learn(self, answer: Mapping[str, object]) -> None:
        coordinated = answer.get("coordinated")
        policy = answer.get("policy")
        if isinstance(coordinated, bool):
            self._stored["coordinated"] = coordinated
        if isinstance(policy, dict):
            self._stored["policy"] = policy
        write_json(self._path, self._stored)


def _git(root: str, *arguments: str, stdin: str | None = None) -> str:
    try:
        found = subprocess.run(  # noqa: S603 (git from PATH with fixed arguments, no shell)
            ["git", "-C", root, *arguments],  # noqa: S607
            input=stdin,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return found.stdout if found.returncode == 0 else ""


def _entries(tokens: list[str]) -> Iterator[tuple[str, list[str]]]:
    """``(status, paths)`` from ``--name-status -z`` tokens, skipping the commit ids of ``diff-tree --stdin``."""
    position = 0
    while position < len(tokens):
        token = tokens[position]
        if _OBJECT.match(token):
            position += 1
            continue
        status = token[:1]
        width = 2 if status in ("R", "C") else 1
        yield status, tokens[position + 1 : position + 1 + width]
        position += 1 + width


def _paths(tokens: list[str]) -> list[Path_]:
    found: list[Path_] = []
    for status, names in _entries(tokens):
        if status == "R" and len(names) == 2:
            found += [{"path": names[0], "op": "move_from"}, {"path": names[1], "op": "move_to"}]
        elif status == "C" and len(names) == 2:
            found.append({"path": names[1], "op": "create"})
        elif names:
            op = {"A": "create", "D": "delete"}.get(status, "modify")
            found.append({"path": names[0], "op": op})
    return found


def _staged(root: str) -> list[Path_]:
    return _paths([token for token in _git(root, "diff", "--cached", "--name-status", "-M", "-z").split("\0") if token])


def _commit_paths(root: str, commits: list[str]) -> list[Path_]:
    if not commits:
        return []
    output = _git(
        root, "diff-tree", "--stdin", "-r", "-M", "--name-status", "-z", "--root", stdin="\n".join(commits) + "\n"
    )
    unique: dict[tuple[str, str], Path_] = {}
    for entry in _paths([token for token in output.split("\0") if token]):
        unique.setdefault((entry["path"], entry["op"]), entry)
    return list(unique.values())


def _push_refs(stdin: str) -> Iterator[tuple[str, str, str]]:
    """``(remote ref, local sha, remote sha)`` of each ref being pushed; deletions are skipped."""
    for line in stdin.splitlines():
        parts = line.split()
        if len(parts) == 4 and not _ZERO.match(parts[1]):
            yield parts[2], parts[1], parts[3]


def _missing_commits(root: str, local: str, remote: str) -> list[str]:
    """The commits of ``local`` that the remote lacks (``git rev-list``).

    A new branch, or a remote head this clone has not fetched, is compared with every remote-tracking branch.
    """
    known = not _ZERO.match(remote) and bool(_git(root, "rev-parse", "--verify", "--quiet", f"{remote}^{{commit}}"))
    exclude = [f"^{remote}"] if known else ["--not", "--remotes"]
    return _git(root, "rev-list", local, *exclude).split()
