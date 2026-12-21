"""Run ``baton`` in-process against a test server, signed in, and read its exit code, stdout and stderr."""

from __future__ import annotations

import io
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.secrets import admin_item, device_item, session_item

ORG = "org_01jfb0q4z6x8n2m4k6h8g0f2d4"
DEVICE = "dev_01jfb0q4z6x8n2m4k6h8g0f2d4"
PROJECT = "prj_01jfb0q4z6x8n2m4k6h8g0f2d4"
MEMBER = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4"
SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"


class Baton:
    """``baton …`` with a sandboxed environment; ``env`` and ``cwd`` may change between calls."""

    def __init__(self, sandbox: dict[str, str], origin: str, cwd: Path) -> None:
        self.env = dict(sandbox)
        self.origin = origin
        self.cwd = cwd
        self.slept: list[float] = []
        self.opened: list[str] = []
        self.terminal = False
        self.sleep: Callable[[float], None] = self.slept.append

    def __call__(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), (_Terminal() if self.terminal else io.StringIO())
        context = Context(self.env, out=out, err=err, cwd=str(self.cwd), sleep=self.sleep, opener=self.opened.append)
        code = run(list(arguments), context)
        return code, out.getvalue(), err.getvalue()

    @property
    def data(self) -> Path:
        return Path(self.env["BATON_DATA_DIR"])

    def store(self, item: Any, secret: str, seconds: int | None = None) -> None:
        CredentialStore(self.env).set(item, secret, expires_in=seconds)

    def with_admin_token(self) -> Baton:
        self.store(admin_item(self.origin), "btn_adm_secret", 3600)
        return self

    def in_agent_session(self, session: str = SESSION, token: str = "btn_ses_secret") -> Baton:  # noqa: S107
        self.store(session_item(self.origin, session), token, 43_200)
        self.env["BATON_SESSION"] = session
        return self


class _Terminal(io.StringIO):
    """Standard error as a terminal shows it: commands may open the browser."""

    def isatty(self) -> bool:
        return True


def signed_in(sandbox: dict[str, str], origin: str, cwd: Path) -> Baton:
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=origin, organization_id=ORG, organization_slug="acme", device_id=DEVICE),
    )
    baton = Baton(sandbox, origin, cwd)
    baton.store(device_item(origin), "btn_dev_secret")
    return baton


def git_folder(root: Path, remote: str = "git@github.com:Acme/Market-Study.git") -> Path:
    """A git working folder bound to a remote, so commands default to its project."""
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "remote.origin.url", remote], cwd=root, check=True)
    return root
