"""Claude Code and Codex, simulated from their recorded hook payloads (R20.3).

A simulated host does what the real one does around each tool call, and nothing more:

1. It takes the recorded payload of the event (``packages/cli/tests/fixtures/hosts/<host>-<version>/``) and rebinds
   only what differs on this machine: the repository root, the home folder, the session, turn and tool-use ids, and
   the tool input of the edit. Every other recorded field reaches the hook unchanged.
2. It runs the hook commands baton ships for that host, event and tool, with their timeout: Claude Code those of
   its plugin manifest (``integrations/claude-code-plugin``) in exec form with no shell (ADR 0022, decision 4);
   Codex, whose plugin ships no hooks (D312), those ``baton hooks install --codex`` writes, through a shell.
   The payload goes to stdin as UTF-8 bytes, with the host's own environment markers.
3. It reads the answer as the host does: ``permissionDecision: deny`` (or exit code 2) blocks the tool; a timeout or
   another failure lets the tool run (``onFailure: continue``); ``additionalContext`` and deny reasons are what the
   model sees.
4. When the tool may run, it really edits the file on disk, then sends the post-tool event, so git later sees the
   change.
"""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import shutil
import string
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from e2e.harness import processes
from e2e.harness.cli import ClientMachine, scripts_directory
from e2e.harness.errors import FeatureMissingError
from e2e.harness.paths import CLAUDE_CODE_PLUGIN, HOST_FIXTURES

HostKind = Literal["claude-code", "codex"]
Shell = Literal["bash", "sh", "powershell", "pwsh", "cmd"]

RECORDED_VERSIONS: dict[HostKind, str] = {"claude-code": "claude-code-2.1.353", "codex": "codex-cli-0.177.4"}
DEFAULT_TIMEOUT_SECONDS = 60.0


def _uuid7() -> str:
    """A version 7 UUID (time ordered), the shape of Codex session and turn ids."""
    milliseconds = time.time_ns() // 1_000_000
    value = (milliseconds & ((1 << 48) - 1)) << 80 | 0x7 << 76 | secrets.randbits(12) << 64
    value |= 0b10 << 62 | secrets.randbits(62)
    return str(uuid.UUID(int=value))


def _claude_tool_use_id() -> str:
    alphabet = string.ascii_letters + string.digits
    return "toolu_01" + "".join(secrets.choice(alphabet) for _ in range(24))


def _project_folder(root: str) -> str:
    """Claude Code's transcript folder name for a working directory: every non-alphanumeric character as ``-``."""
    return re.sub(r"[^A-Za-z0-9]", "-", root)


@dataclass(frozen=True)
class FixtureSet:
    """One host version's recorded payloads and the context they were recorded in."""

    host: HostKind
    directory: Path
    root: str
    home: str
    environment: Mapping[str, str]

    @classmethod
    def load(cls, host: HostKind, version_directory: str | None = None) -> FixtureSet:
        directory = HOST_FIXTURES / (version_directory or RECORDED_VERSIONS[host])
        context_file = directory / "context.json"
        if not context_file.is_file():
            raise FeatureMissingError(f"the recorded {host} payloads ({directory.name}) are not built yet")
        context = json.loads(context_file.read_text(encoding="utf-8"))
        start = json.loads((directory / "SessionStart.json").read_text(encoding="utf-8"))
        marker = "/.claude/" if host == "claude-code" else "/.codex/"
        home = str(start["transcript_path"]).split(marker, 1)[0]
        return cls(host, directory, str(context["root"]), home, dict(context.get("environment", {})))

    def payload(self, name: str) -> dict[str, Any]:
        path = self.directory / f"{name}.json"
        if not path.is_file():
            raise FeatureMissingError(f"the recorded {self.host} payload {self.directory.name}/{path.name} is missing")
        loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return loaded


@dataclass(frozen=True)
class HookCommand:
    event: str
    matcher: str | None
    command: str
    args: tuple[str, ...] | None  # exec form (Claude Code); None means the command runs through a shell
    timeout: float
    windows_command: str | None = None


def codex_install_document() -> dict[str, Any]:
    """The ``hooks.json`` that ``baton hooks install --codex`` writes, from a throwaway home (never this machine's).

    The Codex plugin ships no hooks (packaging.md, D312): the CLI writes the eight user entries, each its absolute
    launcher path and ``hook codex <event>``, which Codex trusts by the entry alone. The home, Codex's home and the
    CLI's data directory are all the throwaway folder's, so the install reads no login or setting of this machine.
    """
    launcher = shutil.which("baton", path=str(scripts_directory()))
    if launcher is None:
        raise FeatureMissingError("the baton command is not installed in the workspace (uv sync)")
    with tempfile.TemporaryDirectory(prefix="baton-codex-home-") as scratch:
        home = Path(scratch)
        environment = {"PATH": str(scripts_directory()), "HOME": str(home), "USERPROFILE": str(home)}
        environment.update(CODEX_HOME=str(home / ".codex"), BATON_DATA_DIR=str(home / "baton-data"))
        for name in ("SYSTEMROOT", "SystemRoot", "TEMP", "TMP"):  # Windows needs these to start a process
            if name in os.environ:
                environment[name] = os.environ[name]
        done = processes.run([launcher, "hooks", "install", "--codex"], cwd=home, env=environment, timeout=60)
        manifest = home / ".codex" / "hooks.json"
        if done.returncode != 0 or not manifest.is_file():
            raise FeatureMissingError(f"baton hooks install --codex wrote no hooks: {done.stderr_text.strip()}")
        return json.loads(manifest.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class HookTable:
    host: HostKind
    commands: tuple[HookCommand, ...]

    @classmethod
    def from_plugin(cls, host: HostKind) -> HookTable:
        """The hooks baton ships for ``host``: the Claude Code plugin's manifest; for Codex, what the CLI installs."""
        if host == "codex":
            return cls.from_codex_install()
        manifest = CLAUDE_CODE_PLUGIN / "hooks" / "hooks.json"
        if not manifest.is_file():
            raise FeatureMissingError(f"the {host} plugin's hook manifest ({manifest.name}) is not built yet")
        return cls.from_document(host, json.loads(manifest.read_text(encoding="utf-8")))

    @classmethod
    def from_codex_install(cls) -> HookTable:
        """What ``baton hooks install --codex`` writes (``codex_install_document``), as commands to run."""
        return cls.from_document("codex", codex_install_document())

    @classmethod
    def from_document(cls, host: HostKind, document: Mapping[str, Any]) -> HookTable:
        commands: list[HookCommand] = []
        for event, groups in document["hooks"].items():
            for group in groups:
                for hook in group["hooks"]:
                    if hook.get("type", "command") != "command":
                        continue
                    arguments = hook.get("args")
                    commands.append(
                        HookCommand(
                            event=event,
                            matcher=group.get("matcher"),
                            command=str(hook["command"]),
                            args=tuple(str(a) for a in arguments) if arguments is not None else None,
                            timeout=float(hook.get("timeout", DEFAULT_TIMEOUT_SECONDS)),
                            windows_command=hook.get("commandWindows"),
                        )
                    )
        return cls(host, tuple(commands))

    def with_timeout(self, event: str, seconds: float) -> HookTable:
        """The same table with one event's hooks cut off after ``seconds``: a host that gives up on a slow hook."""
        commands = tuple(replace(c, timeout=seconds) if c.event == event else c for c in self.commands)
        return HookTable(self.host, commands)

    def for_event(self, event: str, tool_name: str | None = None) -> list[HookCommand]:
        selected: list[HookCommand] = []
        for command in self.commands:
            if command.event != event:
                continue
            if tool_name is not None and command.matcher not in (None, "", "*"):
                # Claude Code matches the tool name against the whole matcher; Codex treats it as a regex search.
                matched = (
                    re.fullmatch(command.matcher, tool_name)
                    if self.host == "claude-code"
                    else re.search(command.matcher, tool_name)
                )
                if matched is None:
                    continue
            selected.append(command)
        return selected


@dataclass(frozen=True)
class HookRun:
    """One hook process: what the host sent, what came back, and how the host reads it."""

    event: str
    command: HookCommand
    argv: tuple[str, ...]
    payload: Mapping[str, Any]
    completed: processes.Completed

    @property
    def output(self) -> dict[str, Any] | None:
        if self.completed.timed_out or self.completed.returncode != 0 or not self.completed.stdout.strip():
            return None
        try:
            parsed = json.loads(self.completed.stdout)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    @property
    def specific(self) -> dict[str, Any]:
        specific = (self.output or {}).get("hookSpecificOutput")
        return specific if isinstance(specific, dict) else {}

    @property
    def decision(self) -> str | None:
        decision = self.specific.get("permissionDecision")
        return str(decision) if decision is not None else None

    @property
    def blocks(self) -> bool:
        """Whether the host refuses the tool call: a deny decision, or exit code 2 on a pre-tool hook."""
        return self.decision == "deny" or (self.event == "PreToolUse" and self.completed.returncode == 2)

    @property
    def model_text(self) -> list[str]:
        """What the model reads from this hook."""
        texts: list[str] = []
        if self.event == "PreToolUse" and self.completed.returncode == 2:
            texts.append(self.completed.stderr_text)
        for key in ("permissionDecisionReason", "additionalContext"):
            value = self.specific.get(key)
            if isinstance(value, str) and value:
                texts.append(value)
        return texts

    @property
    def ascii_only(self) -> bool:
        return all(byte < 0x80 for byte in self.completed.stdout)


@dataclass(frozen=True)
class ToolCall:
    tool: str
    path: Path
    pre: tuple[HookRun, ...]
    post: tuple[HookRun, ...]
    applied: bool

    @property
    def denied(self) -> bool:
        return not self.applied

    @property
    def reason(self) -> str:
        return "\n".join(text for run in self.pre for text in run.model_text)


@dataclass
class SimulatedHost:
    """One session of Claude Code or Codex in one checkout, on one client machine."""

    kind: HostKind
    machine: ClientMachine
    root: Path
    hooks: HookTable | None = None
    fixtures: FixtureSet | None = None
    shell: Shell | None = None
    session_id: str = ""
    model_context: list[str] = field(default_factory=list[str])
    runs: list[HookRun] = field(default_factory=list[HookRun])

    def __post_init__(self) -> None:
        self.fixtures = self.fixtures or FixtureSet.load(self.kind)
        self.hooks = self.hooks or HookTable.from_plugin(self.kind)
        self.session_id = self.session_id or (str(uuid.uuid4()) if self.kind == "claude-code" else _uuid7())
        self._turn_id = _uuid7()
        self._env_file = self.machine.root / f"claude-env-{self.session_id}.sh"
        self._open = False

    # The events a host session goes through.

    def start(self, source: str = "startup") -> list[HookRun]:
        self._open = True
        return self._fire("SessionStart", self._payload("SessionStart", source=source))

    def prompt(self, text: str = "Continue with the task.") -> list[HookRun]:
        self._turn_id = _uuid7()
        return self._fire("UserPromptSubmit", self._payload("UserPromptSubmit", prompt=text))

    def stop(self) -> list[HookRun]:
        return self._fire("Stop", self._payload("Stop"))

    def end(self) -> list[HookRun]:
        self._open = False
        return self._fire("SessionEnd", self._payload("SessionEnd"))

    def close(self) -> list[HookRun]:
        """Quit the host, as a person closing it does: ``SessionEnd`` when its session is still open, else nothing.

        The session end stops the session's heartbeat. A real host's heartbeat also stops when the host's process
        ends, but the suite's host process is pytest, a Python process the heartbeat takes for a launcher of the
        hook and walks past, so a simulated host left open keeps its heartbeat beating after the scenario.
        """
        return self.end() if self._open else []

    def edit(self, path: str, old: str, new: str, *, as_named: str | None = None) -> ToolCall:
        """Change ``old`` to ``new`` in the repository file ``path``: Claude Code's Edit, Codex's apply_patch update.

        ``as_named`` is the file as the agent names it, when that differs from the checkout's own path: another case
        or a lowercase drive letter on Windows, where the volume finds the same file."""
        target = self.root / path
        named = as_named if as_named is not None else str(target)
        if self.kind == "claude-code":
            tool = "Edit"
            pre = self._payload(
                "PreToolUse.Edit", tool_input={"file_path": named, "old_string": old, "new_string": new}
            )
        else:
            tool = "apply_patch"
            patch = _patch("Update", named, old=old, new=new)
            pre = self._payload("PreToolUse.apply_patch.update", tool_input={"command": patch})
        return self._tool(tool, target, pre, apply=lambda: _replace(target, old, new), old=old, new=new)

    def create(self, path: str, content: str) -> ToolCall:
        """Create the repository file ``path``: Claude Code's Write, Codex's apply_patch add."""
        target = self.root / path
        if self.kind == "claude-code":
            tool = "Write"
            pre = self._payload("PreToolUse.Write", tool_input={"file_path": str(target), "content": content})
        else:
            tool = "apply_patch"
            pre = self._payload(
                "PreToolUse.apply_patch.add", tool_input={"command": _patch("Add", target, new=content)}
            )

        def write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")

        return self._tool(tool, target, pre, apply=write, old="", new=content)

    def bash_environment(self) -> dict[str, str]:
        """The environment of the agent's own shell commands (git commits included).

        Claude Code applies what SessionStart hooks wrote to ``CLAUDE_ENV_FILE`` to later Bash commands, which is
        how ``BATON_SESSION`` can reach a commit's pre-commit hook (contracts/hooks.md, "Session resolution").
        """
        environment = self.machine.environment(self._host_environment())
        if self.kind == "claude-code" and self._env_file.is_file():
            for line in self._env_file.read_text(encoding="utf-8").splitlines():
                found = re.fullmatch(r"\s*export\s+([A-Za-z_][A-Za-z0-9_]*)=(?:\"(.*)\"|'(.*)'|(\S*))\s*", line)
                if found:
                    environment[found.group(1)] = next(g for g in found.groups()[1:] if g is not None)
        return environment

    # How a host runs its hooks.

    def _tool(
        self, tool: str, target: Path, pre_payload: dict[str, Any], *, apply: Callable[[], None], old: str, new: str
    ) -> ToolCall:
        pre = tuple(self._fire("PreToolUse", pre_payload, tool_name=tool))
        if any(run.blocks for run in pre):
            return ToolCall(tool, target, pre, (), applied=False)
        original = target.read_text(encoding="utf-8") if target.is_file() else ""
        apply()
        post_payload = self._post_payload(tool, pre_payload, target, original=original, old=old, new=new)
        post = tuple(self._fire("PostToolUse", post_payload, tool_name=tool))
        return ToolCall(tool, target, pre, post, applied=True)

    def _fire(self, event: str, payload: dict[str, Any], *, tool_name: str | None = None) -> list[HookRun]:
        assert self.hooks is not None
        runs: list[HookRun] = []
        for command in self.hooks.for_event(event, tool_name):
            argv = self._argv(command)
            environment = self.machine.environment(self._host_environment(event))
            completed = processes.run(
                argv,
                cwd=self.root,
                env=environment,
                timeout=command.timeout,
                stdin=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            )
            run = HookRun(event, command, tuple(argv), payload, completed)
            runs.append(run)
            self.runs.append(run)
            self.model_context.extend(run.model_text)
        return runs

    def _argv(self, command: HookCommand) -> list[str]:
        environment = self.machine.environment()
        if command.args is not None:
            # Exec form: the host resolves the program on PATH and runs it with no shell.
            program = shutil.which(command.command, path=environment.get("PATH")) or command.command
            return [program, *command.args]
        text = command.windows_command if processes.IS_WINDOWS and command.windows_command else command.command
        return shell_argv(self.shell or ("powershell" if processes.IS_WINDOWS else "bash"), text)

    def _host_environment(self, event: str | None = None) -> dict[str, str]:
        assert self.fixtures is not None
        environment = {key: self._rebind_text(value) for key, value in self.fixtures.environment.items()}
        if self.kind == "claude-code":
            environment["CLAUDE_PROJECT_DIR"] = str(self.root)
            if event == "SessionStart":
                environment["CLAUDE_ENV_FILE"] = str(self._env_file)
        else:
            environment["CODEX_HOME"] = str(self.machine.home / ".codex")
            environment["CODEX_THREAD_ID"] = self.session_id
        return environment

    # Payloads: the recording, rebound to this machine.

    def _payload(self, name: str, **fields: Any) -> dict[str, Any]:
        assert self.fixtures is not None
        recorded = self.fixtures.payload(name)
        payload: dict[str, Any] = self._rebind(recorded)
        payload["session_id"] = self.session_id
        if "turn_id" in payload:
            payload["turn_id"] = self._turn_id
        if "prompt_id" in payload:
            payload["prompt_id"] = str(uuid.uuid4())
        if "tool_use_id" in payload:
            payload["tool_use_id"] = _claude_tool_use_id() if self.kind == "claude-code" else f"exec-{uuid.uuid4()}"
        for key, value in fields.items():
            if key == "tool_input":
                payload["tool_input"] = {**payload.get("tool_input", {}), **value}
            elif key in payload or key in {"source", "prompt"}:
                payload[key] = value
        return payload

    def _post_payload(
        self, tool: str, pre: Mapping[str, Any], target: Path, *, original: str, old: str, new: str
    ) -> dict[str, Any]:
        if self.kind == "claude-code":
            payload = self._payload(f"PostToolUse.{tool}")
            payload["tool_input"] = copy.deepcopy(pre["tool_input"])
            payload["tool_use_id"] = pre["tool_use_id"]
            response = payload.get("tool_response")
            if isinstance(response, dict):
                response.update({"filePath": str(target)})
                if tool == "Edit":
                    response.update({"oldString": old, "newString": new, "originalFile": original})
                    response["structuredPatch"] = _structured_patch(original, old, new)
                else:
                    response.update({"content": new})
            return payload
        payload = self._payload("PostToolUse.apply_patch.update")
        payload["tool_input"] = copy.deepcopy(pre["tool_input"])
        payload["tool_use_id"] = pre["tool_use_id"]
        letter = "A" if not original else "M"
        payload["tool_response"] = (
            f"Exit code: 0\nWall time: 0 seconds\nOutput:\nSuccess. Updated the following files:\n{letter} {target}\n"
        )
        return payload

    def _replacements(self) -> list[tuple[str, str]]:
        assert self.fixtures is not None
        recorded_session = str(self.fixtures.payload("SessionStart")["session_id"])
        pairs = [
            (_project_folder(self.fixtures.root), _project_folder(str(self.root))),
            (self.fixtures.root, str(self.root)),
            (self.fixtures.home, str(self.machine.home)),
            (recorded_session, self.session_id),
        ]
        return sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)

    def _rebind_text(self, text: str) -> str:
        for recorded, actual in self._replacements():
            text = text.replace(recorded, actual)
        return text

    def _rebind(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._rebind_text(value)
        if isinstance(value, list):
            return [self._rebind(item) for item in value]
        if isinstance(value, dict):
            return {key: self._rebind(item) for key, item in value.items()}
        return value


def _replace(target: Path, old: str, new: str) -> None:
    text = target.read_text(encoding="utf-8")
    if old not in text:
        raise AssertionError(f"the simulated edit expects {old!r} in {target}")
    target.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def shell_argv(shell: Shell, text: str) -> list[str]:
    """How a host runs a hook command through ``shell``: Windows PowerShell 5.1, PowerShell 7, cmd.exe, bash (Git
    Bash on Windows) or sh."""
    match shell:
        case "powershell":
            return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", text]
        case "pwsh":
            return ["pwsh", "-NoProfile", "-NonInteractive", "-Command", text]
        case "cmd":
            return ["cmd.exe", "/d", "/s", "/c", text]
        case "bash":
            return [shutil.which("bash") or "/bin/sh", "-c", text]
        case "sh":
            return ["/bin/sh", "-c", text]


def _patch(action: Literal["Update", "Add"], target: Path | str, *, old: str = "", new: str) -> str:
    lines = ["*** Begin Patch", f"*** {action} File: {target}"]
    if action == "Update":
        lines.append("@@")
        lines += [f"-{line}" for line in old.splitlines()]
    lines += [f"+{line}" for line in new.splitlines()]
    lines.append("*** End Patch")
    return "\n".join(lines)


def _structured_patch(original: str, old: str, new: str) -> list[dict[str, Any]]:
    start = original[: original.find(old)].count("\n") + 1 if old in original else 1
    old_lines, new_lines = old.splitlines() or [""], new.splitlines() or [""]
    return [
        {
            "oldStart": start,
            "oldLines": len(old_lines),
            "newStart": start,
            "newLines": len(new_lines),
            "lines": [f"-{line}" for line in old_lines] + [f"+{line}" for line in new_lines],
        }
    ]
