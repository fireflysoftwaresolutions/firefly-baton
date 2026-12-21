# The baton realm for Keycloak

`realm-baton.json` is the Keycloak 26.8 realm for firefly baton: the console's sign-in client and the MCP
connectors' clients and registration policies ([contracts/mcp-auth.md](../../contracts/mcp-auth.md),
[ADR 0009](../../docs/adr/0009-identity-tokens-and-authentication.md), [ADR 0024](../../docs/adr/0024-agent-held-tokens-and-step-up.md)).
Its settings are the threat model's controls C-SE-01, C-SE-05, C-SE-06 and C-SE-07; a unit test
(`packages/server/tests/unit/identity/test_keycloak_realm.py`) loads the file and checks each one.

## Import

Keycloak replaces `${NAME}` placeholders in an imported realm with environment variables. Set these, then import
(`kc.sh import`, or start Keycloak with `--import-realm` and the file in `/opt/keycloak/data/import/`, as
`deploy/compose/compose.yaml` does; `tools/compose_secrets.py` writes all three for development):

| Variable | Value |
| --- | --- |
| `BATON_PUBLIC_URL` | The baton origin, such as `https://baton.example.org` (no trailing slash) |
| `BATON_CONSOLE_CLIENT_SECRET` | A random secret of at least 32 bytes; the same value goes to baton as `PYFLY_BATON_OIDC_CLIENT_SECRET` |
| `BATON_RESOURCE_CLIENT_SECRET` | A random secret of at least 32 bytes; the same value goes to baton as `PYFLY_BATON_KEYCLOAK_CLIENT_SECRET` |

```bash
/opt/keycloak/bin/kc.sh import --file /opt/keycloak/data/import/realm-baton.json
```

Then configure baton with `baton.oidc.issuer = https://<keycloak>/realms/baton`, `baton.oidc.client-id =
baton-console` and its secret; for MCP connectors, `baton.mcp.oauth.enabled = true` and `baton.keycloak.base-url`
(Keycloak's internal address), `realm = baton`, `client-id = baton-resource` and its secret. No secret is committed:
the file holds only the placeholders. The admin REST API does not fill placeholders: import through `kc.sh`, or fill
them first (`e2e/harness/keycloak.py` `realm_with_values`).

## What the realm holds

| Setting | Value | Control |
| --- | --- | --- |
| Self-registration | off; people join by invitation or a group that administrators manage | C-SE-07, C-BE-04 |
| Email | verified, and editable only by administrators (user profile) | C-SE-07, C-BE-04 |
| Brute-force detection | on: 5 failures, waits growing by a minute up to 15 minutes | C-SE-07 |
| PKCE | S256 enforced on every client by the `baton-code-flow` client policy; no implicit or password grant | C-SE-07 |
| Tokens | access tokens 10 minutes; refresh tokens rotate and are single use; SSO idle 8 hours, 12 hours at most | C-SE-07 |
| `baton-console` | confidential, authorization code only, exact redirect `${BATON_PUBLIC_URL}/auth/callback`, no service account | ADR 0009 |
| `baton-mcp` scope | the only audience mapper: adds `${BATON_PUBLIC_URL}/mcp` to `aud` | C-SE-02 |
| `baton-claude` | public fallback for Claude connectors, PKCE S256, exact claude.ai and claude.com redirects, consent required | C-SE-01, C-SE-05 |
| `baton-claude-code`, `baton-codex`, `baton-vscode` | public clients with loopback redirects for people who add the server by hand | mcp-auth.md |
| `baton-resource` | baton's own confidential client, client credentials only, its service account holds only `realm-management` `view-clients`: baton reads a registered client's redirect URIs to tell its vendor | C-SE-01 |
| Client scopes | `basic` (`sub`, `auth_time`) on every client; `baton-mcp` and `basic` are the defaults of registered clients; `profile` and `email` only on the console | C-SE-02 |
| Connector clients | the `baton-connectors-act-for-people` policy: a client with the `baton-mcp` scope may not authenticate with a secret, so it never gets a client credentials token (Keycloak applies a policy when any of its conditions holds, so the policy has one) | C-SE-07 |
| Dynamic registration (anonymous) | Trusted Hosts `chatgpt.com`, `chat.openai.com`, `claude.ai`, `claude.com` (redirect hosts and the sending host); consent required; full scope off; at most 1,000 clients; only `basic`, `baton-mcp`, the `baton.*` scopes and `offline_access`; no protocol mapper of their own | C-SE-01, C-SE-05, C-SE-06 |
| Groups claim | `groups` from realm groups, in the console's ID token only | C-BE-04 |

Keycloak's administration console must not be reachable on the public host: publish only `/realms/` and `/resources/` through the
proxy (Keycloak's `KC_HOSTNAME_ADMIN` on an internal name).

## Not in this file

- The cleanup of dynamically registered clients without a sign-in within 24 hours (C-SE-06) and the alert at 80 %
  of the client cap are baton's scheduled job, in the MCP authorization step.
- The revocation of a member's offline sessions for one client (C-SE-04): it needs `manage-users` on `baton-resource`,
  which the realm does not grant yet.

## Tests

`packages/server/tests/unit/identity/test_keycloak_realm.py` reads the file; `packages/server/tests/oauth/` starts the
pinned Keycloak with `--import-realm` on it, signs in through the real login form and checks registration, PKCE,
the audience and the server's `/mcp` (needs Docker).
