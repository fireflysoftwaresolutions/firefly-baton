"""Desktop notifications on macOS, Windows and Linux (R47.3), with the text as data, never as part of a script.

- macOS: ``osascript`` runs a fixed script whose ``run`` handler gets the title and the text as arguments.
- Windows: PowerShell shows a toast from a fixed script that reads the text from the environment and adds it as an
  XML text node; no console window opens.
- Linux: ``notify-send`` (libnotify), with the text after ``--`` and ``&``, ``<`` and ``>`` escaped: the
  notification server reads the body as markup, and KDE Plasma and dunst show an ``<a href>`` in it as a link.

Each runs in the background, so a notification never delays the watcher. Without a tool to show it, the warning
goes to the watcher's log. Every line always goes to the log too, which ``baton watch status`` points to.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from xml.sax.saxutils import escape

TITLE = "baton"
_MACOS = ("on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run")
_WINDOWS = (
    "$ErrorActionPreference = 'Stop';"
    " [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]"
    " > $null;"
    " $xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
    " $texts = $xml.GetElementsByTagName('text');"
    " $texts.Item(0).AppendChild($xml.CreateTextNode($env:BATON_NOTIFY_TITLE)) > $null;"
    " $texts.Item(1).AppendChild($xml.CreateTextNode($env:BATON_NOTIFY_TEXT)) > $null;"
    " $toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
    " [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
    "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($toast)"
)
"""PowerShell's own application id, which Windows lets show toasts without an installer registering one."""

Run = Callable[[list[str], dict[str, str]], None]


def _background(command: list[str], environment: dict[str, str]) -> None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(  # noqa: S603 (a fixed program and script; the text is an argument or a variable)
        command,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )


class Notifier:
    def __init__(
        self,
        platform: str = sys.platform,
        *,
        run: Run = _background,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._platform = platform
        self._run = run
        self._which = which

    def __call__(self, text: str) -> None:
        sys.stderr.write(f"baton watch: {text}\n")
        sys.stderr.flush()
        command, environment = self._command(text)
        if command is None:
            return
        try:
            self._run(command, environment)
        except OSError as error:
            sys.stderr.write(f"baton watch: the desktop notification failed ({error})\n")

    def _command(self, text: str) -> tuple[list[str] | None, dict[str, str]]:
        environment = dict(os.environ)
        if self._platform == "darwin":
            program = self._which("osascript")
            if program is None:
                return None, environment
            script = [part for line in _MACOS for part in ("-e", line)]
            return [program, *script, TITLE, text], environment
        if self._platform == "win32":
            program = self._which("powershell")
            if program is None:
                return None, environment
            environment.update(BATON_NOTIFY_TITLE=TITLE, BATON_NOTIFY_TEXT=text)
            options = ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass"]
            return [program, *options, "-Command", _WINDOWS], environment
        program = self._which("notify-send")
        if program is None:
            return None, environment
        return [program, f"--app-name={TITLE}", "--", TITLE, escape(text)], environment
