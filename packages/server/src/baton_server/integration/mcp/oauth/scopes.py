"""The OAuth scopes of the MCP server and the baton scopes each one grants (contracts/mcp-auth.md "Scopes").

A connector asks for every scope by default and the person consents once; effective rights stay the member's roles
(R17.5). ``offline_access`` grants no baton scope: it only lets the vendor refresh its tokens.
"""

from __future__ import annotations

from collections.abc import Iterable

from baton_server.shared.kernel.principal import Scope

BATON_SCOPES_OF: dict[str, frozenset[Scope]] = {
    "baton.read": frozenset({Scope.READ}),
    "baton.claims": frozenset({Scope.CLAIMS}),
    "baton.work": frozenset({Scope.WORK, Scope.PLANS}),
    "baton.ledger": frozenset({Scope.LEDGER}),
    "baton.handoffs": frozenset({Scope.HANDOFFS}),
    "baton.inbox": frozenset({Scope.INBOX}),
}
OFFLINE_ACCESS = "offline_access"
SCOPES_SUPPORTED: tuple[str, ...] = (*BATON_SCOPES_OF, OFFLINE_ACCESS)
# The scopes a 401 challenge names: enough to start a session and claim (mcp-auth.md "Challenges").
CHALLENGE_SCOPES: tuple[str, ...] = ("baton.read", "baton.claims")


def granted(scope_claim: object) -> frozenset[Scope]:
    """The baton scopes an access token's ``scope`` claim grants; unknown OAuth scopes grant nothing."""
    if not isinstance(scope_claim, str):
        return frozenset()
    found: set[Scope] = set()
    for name in scope_claim.split():
        found |= BATON_SCOPES_OF.get(name, frozenset())
    return frozenset(found)


def oauth_scopes_for(needed: Iterable[Scope]) -> tuple[str, ...]:
    """The OAuth scopes that grant every one of ``needed``, in the contract's order (for an insufficient scope
    challenge); a baton scope no OAuth scope grants is left out."""
    wanted = set(needed)
    return tuple(name for name, scopes in BATON_SCOPES_OF.items() if scopes & wanted)
