"""The per-user agent that runs ``baton watch run`` at sign-in (ADR 0039 decision 1, R47.1), without administrator
rights on any system:

- macOS: a LaunchAgent, ``~/Library/LaunchAgents/dev.firefly.baton.watch.plist``, with ``ProcessType`` Background,
  loaded into the member's GUI session with ``launchctl bootstrap``;
- Windows: a scheduled task at the member's own logon, ``baton watch``, with the least privilege, from a
  task definition in the data directory (``schtasks /Create /XML``), started at once;
- Linux: a ``systemd --user`` unit, ``~/.config/systemd/user/baton-watch.service``, enabled and started.

Each runs ``baton watch run --agent`` and restarts it when it fails; the agent ends as done, and is not restarted, when
it cannot watch until the member acts (another watcher runs, the ``watch`` extra is missing). Its log is
``watch/agent.log`` in the data directory on macOS (launchd writes it) and on Windows (the watcher writes it, as
``pythonw.exe`` gives it no console); on Linux the journal has it (``journalctl --user -u baton-watch``). Uninstall
on Windows also removes the definition of a task someone deleted by hand.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from xml.sax.saxutils import escape

from baton_cli.context import CommandError
from baton_cli.hook.files import data_dir, ensure_private_dir

AGENT_LOG = Path("watch") / "agent.log"
"""The agent's log in the data directory: launchd writes it on macOS, and ``baton watch run`` itself without a
console (``pythonw.exe`` on Windows)."""
LABEL = "dev.firefly.baton.watch"
TASK = "baton watch"
UNIT = "baton-watch.service"
Run = Callable[[list[str]], tuple[int, str]]
RECOVER = "meanwhile baton watch run in a terminal watches the same folders"


def run_system(command: list[str]) -> tuple[int, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(  # noqa: S603 (the system's own tool, fixed arguments)
            command, capture_output=True, text=True, check=False, creationflags=flags
        )
    except OSError as error:
        return 127, str(error)
    return done.returncode, (done.stderr or done.stdout).strip()


def definition_path(platform: str, environment: Mapping[str, str]) -> Path:
    home = Path(environment.get("HOME") or environment.get("USERPROFILE") or Path.home())
    if platform == "darwin":
        return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    if platform == "win32":
        return data_dir(environment) / "watch" / "agent-task.xml"
    config = environment.get("XDG_CONFIG_HOME", "").strip()
    base = Path(config) if config and Path(config).is_absolute() else home / ".config"
    return base / "systemd" / "user" / UNIT


def install(
    platform: str,
    environment: Mapping[str, str],
    *,
    launcher: list[str],
    uid: int | None,
    run: Run = run_system,
) -> Path:
    """Write the agent's definition and have the system run it now and at every sign-in; the definition's path."""
    path = definition_path(platform, environment)
    command = [*launcher, "watch", "run", "--agent"]
    if platform == "darwin":
        _write(path, _plist(command, environment))
        run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"])  # an earlier version of it, if one is loaded
        _check(run(["launchctl", "bootstrap", f"gui/{uid}", str(path)]), "launchctl bootstrap")
    elif platform == "win32":
        ensure_private_dir(path.parent)
        _write(path, _task(command, environment))
        _check(run(["schtasks", "/Create", "/TN", TASK, "/XML", str(path), "/F"]), "schtasks /Create")
        _check(run(["schtasks", "/Run", "/TN", TASK]), "schtasks /Run")
    else:
        _write(path, _unit(command, environment).encode("utf-8"))
        _check(run(["systemctl", "--user", "daemon-reload"]), "systemctl --user daemon-reload")
        _check(run(["systemctl", "--user", "enable", "--now", UNIT]), "systemctl --user enable")
    return path


def uninstall(platform: str, environment: Mapping[str, str], *, uid: int | None, run: Run = run_system) -> Path | None:
    """Stop the agent and remove its definition; the path removed, or None when none was installed."""
    path = definition_path(platform, environment)
    if not path.exists():
        return None
    if platform == "darwin":
        run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"])
    elif platform == "win32":
        run(["schtasks", "/End", "/TN", TASK])
        deleted = run(["schtasks", "/Delete", "/TN", TASK, "/F"])
        if deleted[0] != 0 and run(["schtasks", "/Query", "/TN", TASK])[0] == 0:
            _check(deleted, "schtasks /Delete")  # still registered; a task deleted by hand leaves only its definition
    else:
        run(["systemctl", "--user", "disable", "--now", UNIT])
    path.unlink()
    if platform not in ("darwin", "win32"):
        run(["systemctl", "--user", "daemon-reload"])
    return path


def installed(platform: str, environment: Mapping[str, str]) -> Path | None:
    path = definition_path(platform, environment)
    return path if path.exists() else None


def launcher_for_agent(launcher: list[str], platform: str = sys.platform) -> list[str]:
    """On Windows, ``pythonw.exe`` beside this Python runs the watcher without a console window at every logon."""
    if platform != "win32":
        return launcher
    windowless = Path(sys.executable).with_name("pythonw.exe")
    return [str(windowless), "-m", "baton_cli"] if windowless.is_file() else launcher


# Definitions ----------------------------------------------------------------------------------------------------


def _kept_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """What the agent needs of the installing environment: the data directory, when it is not the default."""
    return {name: environment[name] for name in ("BATON_DATA_DIR",) if environment.get(name)}


def _plist(command: list[str], environment: Mapping[str, str]) -> bytes:
    log = str(data_dir(environment) / AGENT_LOG)
    agent: dict[str, object] = {
        "Label": LABEL,
        "ProgramArguments": command,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Background",
        "ThrottleInterval": 30,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }
    kept = _kept_environment(environment)
    if kept:
        agent["EnvironmentVariables"] = kept
    return plistlib.dumps(agent)


def _systemd_quote(text: str) -> str:
    """One word of a unit file: double-quoted, with systemd's specifiers and variables written literally."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def _unit(command: list[str], environment: Mapping[str, str]) -> str:
    lines = [
        "[Unit]",
        "Description=baton watch: records the edits in your folders that are not git",
        "",
        "[Service]",
        "ExecStart=" + " ".join(_systemd_quote(part) for part in command),
        "Restart=on-failure",
        "RestartSec=30",
    ]
    lines += [
        f"Environment={_systemd_quote(f'{name}={value}')}" for name, value in _kept_environment(environment).items()
    ]
    lines += ["", "[Install]", "WantedBy=default.target", ""]
    return "\n".join(lines)


def _task(command: list[str], environment: Mapping[str, str]) -> bytes:
    """Task Scheduler keeps no environment of its own for a task: a data directory that is not the default travels
    as ``baton watch run --data-dir``."""
    user = f"{environment.get('USERDOMAIN', '')}\\{environment.get('USERNAME', '')}".lstrip("\\")
    kept = _kept_environment(environment)
    if "BATON_DATA_DIR" in kept:
        command = [*command, "--data-dir", kept["BATON_DATA_DIR"]]
    program, arguments = command[0], subprocess.list2cmdline(command[1:])
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>baton watch: records the edits in your folders that are not git</Description>
  </RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId></LogonTrigger></Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{escape(program)}</Command><Arguments>{escape(arguments)}</Arguments></Exec>
  </Actions>
</Task>
"""
    return xml.encode("utf-16")


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def _check(result: tuple[int, str], what: str) -> None:
    code, output = result
    if code != 0:
        raise CommandError(f"{what} failed ({output or f'exit {code}'}): run baton watch install again; {RECOVER}")
