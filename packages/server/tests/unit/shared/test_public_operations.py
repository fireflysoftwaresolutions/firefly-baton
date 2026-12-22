"""Which requests pass the authentication filter without credentials: the contract's public operations, whose path
parameters each match one segment (D160's choice of an organization has one)."""

from __future__ import annotations

import pytest

from baton_server.shared.web.security import is_public


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/auth/login"),
        ("GET", "/auth/organizations"),
        ("POST", "/auth/organizations/harbor-studio:choose"),
        ("GET", "/.well-known/oauth-protected-resource/mcp"),
        ("GET", "/.well-known/oauth-protected-resource/mcp/all"),
    ],
)
def test_a_public_operation_passes(method: str, path: str) -> None:
    assert is_public(method, path)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/auth/organizations/harbor-studio:choose"),
        ("POST", "/auth/organizations"),
        ("POST", "/auth/organizations/acme/projects:choose"),
        ("POST", "/auth/organizations/acme:choose/again"),
        ("POST", "/auth/organizations/a:b:choose"),
        ("POST", "/auth/organizations/:choose"),
        ("GET", "/auth/organizations/acme"),
        ("GET", "/v1/metadata"),
        ("GET", "/auth/login/../../v1/members"),
    ],
)
def test_anything_else_needs_credentials(method: str, path: str) -> None:
    assert not is_public(method, path)
