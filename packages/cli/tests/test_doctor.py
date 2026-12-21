"""``baton doctor`` reports what silently weakens coordination (R12.11, AB-34, C-DX-09), and debug output is redacted
(C-DX-11)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Reply

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook.debug import debug, redact
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.secrets import device_item


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _doctor(sandbox: dict[str, str], cwd: Path) -> tuple[int, dict[str, tuple[str, str]]]:
    out = io.StringIO()
    code = run(["doctor", "--json"], Context(dict(sandbox), out=out, err=io.StringIO(), cwd=str(cwd)))
    checks: list[dict[str, Any]] = json.loads(out.getvalue())["checks"]
    return code, {check["name"]: (check["state"], check["detail"]) for check in checks}


def _signed_in(sandbox: dict[str, str], server: FakeServer) -> None:
    remember_login(
        Path(sandbox["BATON_DATA_DIR"]),
        Login(origin=server.origin, organization_id="o", organization_slug="acme", device_id="d"),
    )
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    server.routes[("GET", "/v1/meta")] = Reply(200, {"service": "firefly-baton"})
    server.routes[("GET", "/v1/me")] = Reply(200, {"member": {}})


def test_a_healthy_device_passes(sandbox: dict[str, str], repository: Path, server: FakeServer) -> None:
    _signed_in(sandbox, server)
    run(["hooks", "install"], Context(dict(sandbox), out=io.StringIO(), err=io.StringIO(), cwd=str(repository)))

    code, checks = _doctor(sandbox, repository)

    assert code == 0
    assert checks["server"][0] == "ok"
    assert checks["claude-code hooks"] == ("ok", "8 entries")
    assert checks["git pre-commit"] == ("ok", "installed")


def test_not_signed_in_fails(sandbox: dict[str, str], repository: Path) -> None:
    code, checks = _doctor(sandbox, repository)

    assert code == 2
    assert checks["login"][0] == "fail"


def test_disabled_hooks_and_an_overridden_git_hook_are_reported(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    _signed_in(sandbox, server)
    run(["hooks", "install"], Context(dict(sandbox), out=io.StringIO(), err=io.StringIO(), cwd=str(repository)))
    settings = repository / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"disableAllHooks": True}), encoding="utf-8")
    subprocess.run(
        ["git", "config", "hook.baton-pre-commit.command", "true"],
        cwd=repository,
        check=True,
        env={**os.environ, **sandbox},
    )

    code, checks = _doctor(sandbox, repository)

    assert code == 2
    assert checks["claude-code hooks"][0] == "fail"
    assert "disableAllHooks" in checks["claude-code hooks"][1]
    assert checks["git pre-commit"][0] == "fail"
    assert "overridden" in checks["git pre-commit"][1]


def test_a_hook_entry_whose_launcher_moved_is_reported(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    _signed_in(sandbox, server)
    target = Path(sandbox["CLAUDE_CONFIG_DIR"]) / "settings.json"
    target.parent.mkdir(parents=True)
    moved = {"type": "command", "command": str(repository / "gone" / "baton"), "args": ["hook", "claude-code", "stop"]}
    target.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [moved]}]}}), encoding="utf-8")

    _, checks = _doctor(sandbox, repository)

    assert checks["claude-code hooks"][0] == "fail"
    assert "launcher moved" in checks["claude-code hooks"][1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_a_data_directory_others_can_read_fails(sandbox: dict[str, str], repository: Path, server: FakeServer) -> None:
    _signed_in(sandbox, server)
    os.chmod(sandbox["BATON_DATA_DIR"], 0o755)  # noqa: S103 (the permissive mode under test)

    _, checks = _doctor(sandbox, repository)

    assert checks["data directory"][0] == "fail"


def test_an_unreachable_server_warns_but_does_not_fail(
    sandbox: dict[str, str], repository: Path, server: FakeServer
) -> None:
    _signed_in(sandbox, server)
    server.stop()

    _, checks = _doctor(sandbox, repository)

    assert checks["server"][0] == "warn"


@pytest.mark.parametrize(
    "secret",
    [
        "btn_dev_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcdefg_Ab12Cd",
        "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhbmEifQ.c2lnbmF0dXJl",
    ],
)
def test_debug_output_never_shows_a_token(secret: str, capsys: pytest.CaptureFixture[str]) -> None:
    debug({"BATON_DEBUG": "1"}, f"POST /v1/sessions Authorization: Bearer {secret} body {secret}")

    err = capsys.readouterr().err
    assert secret not in err
    assert "[redacted]" in err


def test_debug_is_off_by_default_and_redacts_oauth_parameters(capsys: pytest.CaptureFixture[str]) -> None:
    debug({}, "btn_dev_secret")

    assert capsys.readouterr().err == ""
    assert redact("GET /v1/auth/device/token?device_code=abc123&state=xyz") == (
        "GET /v1/auth/device/token?device_code=[redacted]&state=[redacted]"
    )
