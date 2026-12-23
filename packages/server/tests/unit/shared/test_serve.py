"""``baton-server serve`` serves on Uvicorn, the one server whose own handling of forwarded headers it turns off, so a
``pyfly.server.type`` it would otherwise ignore stops the start. ``tests/web/test_rate_limit_sign_in.py`` serves the
platform on the server ``serve`` starts and shows what that server does with ``X-Forwarded-For``."""

from __future__ import annotations

import pyfly.server
import pytest

from baton_server import main


@pytest.mark.parametrize("server_type", ["granian", "hypercorn"])
def test_serve_refuses_another_server_type_before_it_launches(
    monkeypatch: pytest.MonkeyPatch, server_type: str
) -> None:
    launched: list[object] = []
    monkeypatch.setattr(pyfly.server, "launch", lambda *arguments, **options: launched.append(arguments))
    monkeypatch.setenv("PYFLY_PROFILES_ACTIVE", "test")
    monkeypatch.setenv("PYFLY_SERVER_TYPE", server_type)

    with pytest.raises(ValueError, match=r"pyfly\.server\.type is '.+'; baton serves on uvicorn"):
        main.serve()
    assert launched == []
