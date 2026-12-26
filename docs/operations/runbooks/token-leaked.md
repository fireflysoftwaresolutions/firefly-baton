# A token is leaked or stolen

Use this runbook when a baton token (device, session, service account, connector) may be in someone else's hands.

## Detection

- A member reports it, or a scanner finds a `btn_…` string in a repository, a log, or a chat.
- Activity at odd times or from an unexpected country in the journal of that token's member.

## Impact

- Whoever holds the token can act as its member within its scopes until it is revoked. No token an agent holds
  carries `admin`.

## Steps

1. Revoke the token as an admin with the REST operation `revokeToken` (`POST /v1/tokens/{tokenId}:revoke`), with
   `compromised: true` and a reason of at least 10 characters; list tokens with `listTokens` to find its id. A
   member revokes their own device's token with `baton logout`.
2. The revocation is effective on every replica within 5 seconds; `compromised` annotates the period the token
   was usable.
3. Remove the secret from where it leaked (rewrite the repository's history if needed) and rotate any other secret
   found with it.
4. Review the member's journal entries during the usable period with the member.

## Verification

1. A call with the old token answers `401` with the problem type `token-revoked`.
2. The token shows as revoked and compromised in `listTokens`.

## See also

[A device is lost](device-lost.md) · [Security controls](../../security/controls.md)
