"""``baton-server serve`` serves on Uvicorn, the one server whose own handling of forwarded headers it turns off, so a
``pyfly.server.type`` it would otherwise ignore stops the start. ``tests/web/test_rate_limit_sign_in.py`` serves the
platform on the server ``serve`` starts and shows what that server does with ``X-Forwarded-For``."""

from __future__ import annotations

import pyfly.server
import pytest

from baton_server import main
from baton_server.shared.web import security
from baton_server.shared.web.security import Limit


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


def test_serve_refuses_more_workers_than_a_shared_budget_has_tokens_before_it_launches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each worker takes at least 1 token of a shared budget, so 6 workers would give a key 6 of a 5-token budget. Code
    entry, also 5 tokens, is each worker's whole, so the smallest shared budget named is the journaled refusals'."""
    launched: list[object] = []
    monkeypatch.setattr(pyfly.server, "launch", lambda *arguments, **options: launched.append(arguments))
    monkeypatch.setattr(security, "JOURNALED_REFUSALS_PER_DEVICE", Limit(5, 600))
    monkeypatch.setenv("PYFLY_PROFILES_ACTIVE", "test")
    monkeypatch.setenv("PYFLY_SERVER_WORKERS", "6")
    monkeypatch.delenv("PROMETHEUS_MULTIPROC_DIR", raising=False)
    monkeypatch.delenv("_PYFLY_WORKERS", raising=False)

    with pytest.raises(ValueError, match=r"6 workers, .*budget JOURNALED_REFUSALS_PER_DEVICE has 5 tokens"):
        main.serve()
    assert launched == []
