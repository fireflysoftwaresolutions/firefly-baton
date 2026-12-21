"""``WWW-Authenticate`` challenges of ``/mcp`` (RFC 6750, RFC 9728; contracts/mcp-auth.md "Challenges").

pyfly's MCP transport answers a bare ``Bearer``; these name the protected resource metadata and the scopes, so an
OAuth client finds the authorization server, and say when a sign-in ended or a scope is missing. Every value is a
fixed text or a configured URL: no caller input reaches a header.
"""

from __future__ import annotations

from collections.abc import Sequence

from baton_server.integration.mcp.oauth.scopes import CHALLENGE_SCOPES

ENDED_DESCRIPTION = (
    "Your baton sign-in ended. Open baton in your chat app's connector settings and connect again. "
    "Your records in baton are kept."
)


def _quoted(value: str) -> str:
    if '"' in value or "\\" in value or any(ord(character) < 0x20 for character in value):
        raise ValueError("a challenge parameter holds a quote, a backslash or a control character")
    return f'"{value}"'


def sign_in_required(metadata_url: str, *, ended: bool = False) -> str:
    """401: no token, an unusable one, or one that names nobody; ``ended`` for an expired or revoked sign-in."""
    parameters = [f"resource_metadata={_quoted(metadata_url)}", f"scope={_quoted(' '.join(CHALLENGE_SCOPES))}"]
    if ended:
        parameters += [f"error={_quoted('invalid_token')}", f"error_description={_quoted(ENDED_DESCRIPTION)}"]
    return "Bearer " + ", ".join(parameters)


def scope_required(metadata_url: str, scopes: Sequence[str]) -> str:
    """403: a valid token without the scope the tool needs (step-up)."""
    return "Bearer " + ", ".join(
        [
            f"error={_quoted('insufficient_scope')}",
            f"scope={_quoted(' '.join(scopes))}",
            f"resource_metadata={_quoted(metadata_url)}",
        ]
    )
